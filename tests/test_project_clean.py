"""`make project-clean`: the Superseded cards an earlier release left in the Project.

It lists them first (what would go, what stays and why) and deletes only with the code
that very list printed: anything changed since, and nothing is deleted (user decision,
2026-12-29). A card with no fingerprint of what the mirror last wrote is marked: the
human's review of the list stands in for that proof. GitHub is the in-memory fake.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import project_clean
import project_sync
import pytest
from test_project_sync import (
    FakeGitHub,
    TaskSpec,
    _git,
    _make,
    _make_project,
    _write_plan,
    _write_plan_sync,
)
from test_project_sync_delete import (
    FULL,
    GRAPH,
    ITERATION,
    _deletes,
    _ids,
    _plan,
    _replan,
    _seal,
    _touch,
    _touch_field,
)
from test_project_sync_team import MAP, Team, commit, git, make_team, set_status

RENDER: TaskSpec = ("1.3", "Render", [])
B_BRANCH = "feat/1.2-graph"
Touch = Callable[[Team, dict[str, Any]], None]
RE_CODE = re.compile(r"--delete=([0-9a-f]{12})")


def _bare(card: dict[str, Any], *rows: str) -> None:
    """The card's text as the releases before 2026-12-28 wrote it."""
    marker = card["body"].splitlines()[-1]
    head = card["body"].splitlines()[0]
    lines = [head, "", *rows, ""] if rows else [head, ""]
    card["body"] = "\n".join([*lines, f"_{project_sync.NOTICE}_", marker])


def _forget_proofs(root: Path) -> None:
    for path in (root / MAP).glob("*.json"):
        entry = json.loads(path.read_text())
        kept = {k: v for k, v in entry.items() if k not in ("digest", "planned")}
        path.write_text(json.dumps(kept))


@pytest.fixture
def team(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Team:
    """1.2 and its subtask were dropped from the base while only planned, and an earlier
    release left both cards Superseded (its text, no fingerprint)."""
    team = make_team(tmp_path, monkeypatch)
    git(team.a, "checkout", "-q", "main")
    _replan(team.a, _plan(FULL, GRAPH, RENDER), "plan: all")
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    _bare(team.card("1.2"), "- [ ] 1.2.1 Sub 1.2.1")
    _bare(team.card("1.2.1"))
    for plan_id in ("1.2", "1.2.1"):
        team.card(plan_id)["values"]["Status"] = "Superseded"
    _forget_proofs(team.a)
    _replan(team.a, _plan(FULL, RENDER))
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    assert {"1.2", "1.2.1"} <= set(_ids(team))  # no proof: the sync keeps them
    team.gh.calls.clear()
    return team


def _clean(team: Team, *args: str, root: Path | None = None) -> int:
    team.monkeypatch.chdir(root or team.a)
    return project_clean.main(list(args), runner=team.gh)


def _list(team: Team, capsys: pytest.CaptureFixture[str]) -> tuple[str, str]:
    """(what it says, the code to delete with: "" when nothing would go)."""
    capsys.readouterr()
    assert _clean(team) == 0
    out = capsys.readouterr().out
    found = RE_CODE.search(out)
    return out, found[1] if found else ""


def _row(out: str, plan_id: str) -> str:
    """The listed line of a card, with what is said under it."""
    lines = out.splitlines()
    at = next(i for i, line in enumerate(lines) if re.search(rf"\] +{re.escape(plan_id)} ", line))
    end = next((i for i in range(at + 1, len(lines)) if not lines[i].startswith("      ")), None)
    return "\n".join(lines[at:end])


# ── the list ─────────────────────────────────────────────────────────────────


def test_it_lists_and_writes_nothing(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    out, code = _list(team, capsys)
    assert "Would be deleted (2)" in out and code
    for plan_id in ("1.2", "1.2.1"):
        assert "[DELETE]" in _row(out, plan_id) and "no fingerprint" in _row(out, plan_id)
    assert team.gh.writes == []


def test_the_list_is_the_same_twice(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    assert _list(team, capsys) == _list(team, capsys)


def test_live_cards_are_not_listed(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    out, _ = _list(team, capsys)
    assert "Parser" not in out and "Render" not in out


def test_nothing_superseded(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    for plan_id in ("1.2", "1.2.1"):
        team.gh.items.pop(team.card(plan_id)["id"])
    out, code = _list(team, capsys)
    assert "no Superseded card" in out and not code


@pytest.mark.parametrize("planned", [True, False], ids=["planned", "moved-by-hand"])
def test_a_card_with_its_fingerprint_is_not_marked(
    team: Team, capsys: pytest.CaptureFixture[str], planned: bool
) -> None:
    """The fingerprint leaves the Status out: the map says whether it was only planned when
    this clone superseded it."""
    card = team.card("1.2.1")
    path = team.a / MAP / f"{card['id']}.json"
    digest = project_sync.fingerprint(card["title"], card["body"], card["values"])
    entry = {**json.loads(path.read_text()), "digest": digest, "superseded": True}
    path.write_text(json.dumps({**entry, "planned": planned}))
    out, _ = _list(team, capsys)
    assert ("[DELETE]" in _row(out, "1.2.1")) is planned
    assert "no fingerprint" not in _row(out, "1.2.1")


# ── what stays, and why ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("touch", "why"),
    [
        (_touch_field("Gate", "plan 1.2.1: PLAN_APPROVED"), "Gate"),
        (_touch_field("Rounds", 1.0), "Rounds"),
        (_touch_field("PR", "#5"), "PR"),
        (_touch_field("Started", "2026-12-01"), "Started"),
        (_touch_field("Finished", "2026-12-01"), "Finished"),
        (_touch_field("Subtasks", "1/2"), "Subtasks"),
        (_touch_field("Priority", "high"), "priority"),
        (_touch_field("Phase", "07"), "Phase"),
        (_touch("archived", True), "archived"),
        (_touch("assignees", ["ana"]), "assign"),
        (_touch("other_nodes", [ITERATION]), "field"),
        (_touch("title", "1.2.1 Sub 1.2.1 (Ana: keep)"), "text"),
    ],
    ids=[
        "gate",
        "rounds",
        "pr",
        "started",
        "finished",
        "subtasks",
        "field",
        "phase",
        "archived",
        "assignee",
        "iteration",
        "title",
    ],
)
def test_a_subtask_with_work_or_a_human_touch_stays_and_keeps_its_task(
    team: Team, capsys: pytest.CaptureFixture[str], touch: Touch, why: str
) -> None:
    touch(team, team.card("1.2.1"))
    out, code = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2.1") and why in _row(out, "1.2.1")
    assert "[KEEP]" in _row(out, "1.2") and "subtask" in _row(out, "1.2")
    assert not code


@pytest.mark.parametrize("where", ["above", "inside", "below"])
def test_a_text_edited_by_hand_stays(
    team: Team, capsys: pytest.CaptureFixture[str], where: str
) -> None:
    card = team.card("1.2")
    if where == "above":
        card["body"] = "Ana: an idea\n" + card["body"]
    elif where == "inside":
        card["body"] = card["body"].replace("1.2.1 Sub 1.2.1", "1.2.1 Sub 1.2.1, Ana: yes")
    else:
        card["body"] += "\nAna: keep"
    out, code = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2") and "text" in _row(out, "1.2")
    assert "[DELETE]" in _row(out, "1.2.1") and code  # its subtask is still only planned


def test_a_subtask_git_shows_started_stays(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    """Its card says nothing, but some commit of some branch has it in progress."""
    git(team.a, "checkout", "-q", "-b", "wip", "HEAD~1")
    set_status(team.a, "1.2.1", "in_progress")
    commit(team.a, "wip")
    git(team.a, "checkout", "-q", "main")
    out, code = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2.1") and "git" in _row(out, "1.2.1")
    assert "[KEEP]" in _row(out, "1.2") and not code


def test_a_commit_that_names_it_is_work(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    git(team.a, "checkout", "-q", "-b", "wip", "HEAD~1")
    git(team.a, "commit", "-q", "--allow-empty", "-m", "feat: graph [1.2.1]")
    git(team.a, "checkout", "-q", "main")
    out, code = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2.1") and "[KEEP]" in _row(out, "1.2") and not code


def test_the_work_of_a_new_unit_with_its_number_is_not_its_own(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    """A re-plan gave 1.2 and 1.2.1 to other work, which is done."""
    path_plan = _plan(FULL, ("1.2", "Cache", [("1.2.1", "done", [])]), RENDER)
    _write_plan(team.a, path_plan)
    spec = team.a / "docs/plan/phase-01-p01/1.2.1-s.md"
    spec.write_text(spec.read_text().replace("# 1.2.1 Sub 1.2.1", "# 1.2.1 Store"))
    set_status(team.a, "1.2.1", "done")
    _seal(team.a)
    commit(team.a, "feat: cache [1.2.1]")
    git(team.a, "push", "-q", "origin", "main")
    out, code = _list(team, capsys)
    assert "Would be deleted (2)" in out and code


def test_gate_rounds_under_its_number_keep_it(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = team.a / "progress/review_history"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "1.2.1.md").write_text("## Round 1: plan gate, PLAN_APPROVED (2026-12-01 10:00)\n")
    out, code = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2.1") and "review" in _row(out, "1.2.1") and not code


def test_a_task_with_a_branch_stays(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    git(team.b, "push", "-q", "origin", f"HEAD:refs/heads/{B_BRANCH}")
    out, _ = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2") and B_BRANCH in _row(out, "1.2")


def test_a_task_with_a_pr_stays(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    team.gh.prs.append({"number": 5, "headRefName": B_BRANCH, "state": "CLOSED"})
    out, _ = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2") and B_BRANCH in _row(out, "1.2")


def test_what_the_plan_still_has_stays(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    git(team.a, "checkout", "-q", "-b", "feat/1.1-parser")
    _replan(team.a, _plan(FULL, GRAPH, RENDER))
    out, code = _list(team, capsys)
    assert "plan" in _row(out, "1.2") and "plan" in _row(out, "1.2.1") and not code


def test_what_the_base_still_has_stays(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    _replan(team.a, _plan(FULL, GRAPH, RENDER))
    git(team.a, "push", "-q", "origin", "main")
    git(team.a, "checkout", "-q", "-b", "feat/1.1-parser")
    _replan(team.a, _plan(FULL, RENDER))
    out, code = _list(team, capsys)
    assert "base" in _row(out, "1.2") and "base" in _row(out, "1.2.1") and not code


def test_a_phase_stays(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    team.card("01")["values"]["Status"] = "Superseded"
    out, _ = _list(team, capsys)
    assert "[KEEP]" in _row(out, "01") and "phase" in _row(out, "01").casefold()


def test_a_plan_not_approved_keeps_everything(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    for path in (team.a / "progress").glob("*.sha256"):
        path.unlink()
    out, code = _list(team, capsys)
    assert "approved" in _row(out, "1.2") and "approved" in _row(out, "1.2.1") and not code


def test_a_clone_behind_origin_keeps_everything(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    git(team.b, "pull", "-q", "--ff-only", "origin", "main")
    (team.b / "note.txt").write_text("x")
    commit(team.b, "note")
    git(team.b, "push", "-q", "origin", "HEAD:main")
    out, code = _list(team, capsys)
    assert "origin" in _row(out, "1.2") and not code


@pytest.mark.parametrize("broken", ["ls-remote", "log", "show", "for-each-ref", "remote"])
def test_a_git_failure_keeps_everything(
    team: Team,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    broken: str,
) -> None:
    git(team.a, "remote", "set-head", "origin", "main")
    real = project_sync.GitFacts._run

    def flaky(self: project_sync.GitFacts, *args: str) -> str | None:
        return None if args[0] == broken else real(self, *args)

    monkeypatch.setattr(project_sync.GitFacts, "_run", flaky)
    _, code = _list(team, capsys)
    assert not code


def test_a_card_changed_since_its_fingerprint_stays(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    """Its text is one the mirror once wrote, but not what this clone's sync left there."""
    path = team.a / MAP / f"{team.card('1.2.1')['id']}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "digest": "0" * 64}))
    out, code = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2.1") and "fingerprint" in _row(out, "1.2.1") and not code


def test_a_marker_edited_to_another_branch_stays(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    card = team.card("1.2")
    card["body"] = card["body"].replace(f"branch={B_BRANCH}", "branch=feat/none")
    out, _ = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2") and "branch" in _row(out, "1.2")


def test_a_clone_that_never_had_the_cards_keeps_them(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    fresh = team.clone("C")
    capsys.readouterr()
    assert _clean(team, root=fresh) == 0
    out = capsys.readouterr().out
    assert "[KEEP]" in _row(out, "1.2.1") and "map" in _row(out, "1.2.1")
    assert not RE_CODE.search(out)


def test_a_marker_nobody_can_read_only_keeps_its_card(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    card = team.card("1.2.1")
    card["body"] = card["body"].replace("Subtask 1.2.1 branch", "Subtask 1x.2.1 branch")
    out, code = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1x.2.1") and not code


ROUND = "## Round 1: plan gate, PLAN_APPROVED (2026-12-01 10:00)\n"


def _history(root: Path) -> Path:
    path = root / "progress/review_history/1.2.1.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_a_gate_round_on_another_branch_keeps_it(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    git(team.a, "checkout", "-q", "-b", "wip", "HEAD~1")
    _history(team.a).write_text(ROUND)
    commit(team.a, "wip")
    git(team.a, "checkout", "-q", "main")
    out, code = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2.1") and "review" in _row(out, "1.2.1") and not code


def test_gate_rounds_that_cannot_be_read_keep_it(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    _history(team.a).write_bytes(b"\xff\xfe")
    out, code = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2.1") and "review" in _row(out, "1.2.1") and not code


def _reuse_number(team: Team) -> None:
    """A re-plan of 2026-12-01 12:00 gives 1.2 and 1.2.1 to other work."""
    _write_plan(team.a, _plan(FULL, ("1.2", "Cache", [("1.2.1", "pending", [])]), RENDER))
    spec = team.a / "docs/plan/phase-01-p01/1.2.1-s.md"
    spec.write_text(spec.read_text().replace("# 1.2.1 Sub 1.2.1", "# 1.2.1 Store"))
    _write_plan_sync(team.a)
    _seal(team.a)
    _git(team.a, "add", "-A")
    _git(team.a, "commit", "-qm", "plan: cache", date="2026-12-01T12:00:00")
    git(team.a, "push", "-q", "origin", "main")


def _number_was(team: Team, text: str) -> None:
    """On an older branch, Graph was task 1.5; <text> is its commit there."""
    git(team.a, "checkout", "-q", "-b", "wip", "HEAD~1")
    index = team.a / "feature_list.json"
    index.write_text(index.read_text().replace('"1.2', '"1.5'))
    git(team.a, "add", "-A")
    git(team.a, "commit", "-qm", text)
    git(team.a, "checkout", "-q", "main")


@pytest.mark.parametrize("together", [False, True], ids=["renamed", "two-units"])
def test_work_from_before_its_number_and_its_task_changed_counts(
    team: Team, capsys: pytest.CaptureFixture[str], together: bool
) -> None:
    """A subtask of that title was started as 1.5.1 of another task: the same one, unless
    some plan has both."""
    git(team.a, "checkout", "-q", "-b", "wip", "HEAD~1")
    index = team.a / "feature_list.json"
    data = json.loads(index.read_text())
    graph = next(t for t in data["features"] if t["id"] == "1.2")
    other = json.loads(json.dumps(graph).replace("1.2", "1.5").replace("Sub 1.5.1", "Sub 1.2.1"))
    other["title"] = "Chart"
    other["subtasks"][0]["status"] = "in_progress"
    kept = [t for t in data["features"] if together or t is not graph]
    index.write_text(json.dumps({**data, "features": [*kept, other]}))
    commit(team.a, "wip")
    git(team.a, "checkout", "-q", "main")
    out, _ = _list(team, capsys)
    assert ("[DELETE]" in _row(out, "1.2.1")) is together


@pytest.mark.parametrize("older", [False, True], ids=["now", "after-an-older-checkout"])
def test_a_card_the_sync_saw_started_when_it_superseded_it_stays(
    team: Team, capsys: pytest.CaptureFixture[str], older: bool
) -> None:
    """No fingerprint, but this release did see its Status: somebody had moved it. A sync of
    a branch whose plan still lists it does not forget that."""
    (team.a / MAP / f"{team.card('1.2.1')['id']}.json").write_text(
        (team.a / MAP / f"{team.card('1.2.1')['id']}.json")
        .read_text()
        .replace('"superseded": true', '"superseded": false')
    )
    team.card("1.2.1")["values"]["Status"] = "In progress"
    git(team.a, "checkout", "-q", "-b", B_BRANCH)  # its owner's branch
    assert team.sync(team.a) == 0
    assert team.card("1.2.1")["values"]["Status"] == "Superseded"
    git(team.a, "checkout", "-q", "main")
    git(team.a, "branch", "-q", "-D", B_BRANCH)
    if older:
        git(team.a, "checkout", "-q", "-b", "feat/9.9-old", "HEAD~1")
        team.card("1.2")["values"]["Status"] = "Planned"  # live there: its subtask is read
        assert team.sync(team.a) == 0
        git(team.a, "checkout", "-q", "main")
    out, _ = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2.1") and "saw it started" in _row(out, "1.2.1")
    assert "fingerprint differs" not in _row(out, "1.2.1")


def test_a_subtask_card_nobody_can_read_keeps_its_task(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    card = team.card("1.2.1")
    card.update(body="mine now", title="Something else")
    card["values"].pop("Plan ID")
    out, _ = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2") and card["id"] in _row(out, "1.2")


@pytest.mark.parametrize("rest", ['"subtasks": {}', "<<<<<<< HEAD"], ids=["shape", "not-json"])
def test_a_title_in_a_plan_that_cannot_be_read_keeps_it(
    team: Team, capsys: pytest.CaptureFixture[str], rest: str
) -> None:
    """Looked for as text there, however JSON writes its quotes and accents."""
    title = 'Caché "warm"'
    history = project_sync.read_history(project_sync.GitFacts())
    assert history is not None and history.unread == ()
    git(team.a, "checkout", "-q", "-b", "wip")
    (team.a / "feature_list.json").write_text(
        f'{{"phases": [], "features": [{{"id": "9.1", "title": {json.dumps(title)}, {rest}}}]}}'
    )
    commit(team.a, "wip")
    found = project_sync.read_history(project_sync.GitFacts())
    assert found is not None
    assert found.may_have(title) and not found.may_have("Another title")


def test_a_count_edited_by_hand_stays(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    team.card("1.2")["values"]["Subtasks"] = "0/99"
    out, _ = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2") and "Subtasks" in _row(out, "1.2")


def test_a_commit_under_its_former_number_is_work(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    _number_was(team, "feat: graph [1.5.1]")
    out, code = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2") and "[KEEP]" in _row(out, "1.2.1") and not code


def test_a_gate_round_under_its_former_number_keeps_it(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    _number_was(team, "plan: before")
    _history(team.a).with_name("1.5.md").write_text(ROUND)
    out, _ = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2") and "1.5.md" in _row(out, "1.2")


def test_a_later_round_of_a_branch_that_still_had_it_is_its_own(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    """main gave 1.2.1 to other work; a branch from before went on reviewing the old one."""
    _reuse_number(team)
    git(team.a, "checkout", "-q", "-b", "wip", "HEAD~2")
    _history(team.a).write_text(ROUND.replace("2026-12-01", "2027-03-01"))
    commit(team.a, "wip")
    git(team.a, "checkout", "-q", "main")
    out, code = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2.1") and "review" in _row(out, "1.2.1") and not code


AREAS = """
[[areas]]
name = "Core"
paths = ["src/app/**"]
"""


@pytest.mark.parametrize(
    ("name", "value", "goes"),
    [("Area", "Core", True), ("Area", "General", False), ("Release", "v2", False)],
    ids=["its-area", "another-area", "release"],
)
def test_without_fingerprint_a_value_the_plan_does_not_give_stays(
    team: Team, capsys: pytest.CaptureFixture[str], name: str, value: str, goes: bool
) -> None:
    config = team.a / "harness.toml"
    config.write_text(config.read_text() + AREAS)
    _touch_field(name, value)(team, team.card("1.2.1"))
    out, _ = _list(team, capsys)
    assert ("[DELETE]" in _row(out, "1.2.1")) is goes
    assert goes or name in _row(out, "1.2.1")


def test_a_gate_round_of_a_subtask_keeps_its_task(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    """1.2.1's own card is gone: its rounds still say that 1.2 was begun."""
    team.gh.items.pop(team.card("1.2.1")["id"])
    _history(team.a).write_text(ROUND)
    out, code = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2") and "1.2.1.md" in _row(out, "1.2") and not code


def test_a_marker_edited_to_another_task_card_stays(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    card, other = team.card("1.2.1"), team.card("1.3")["id"]
    card["body"] = card["body"].replace(f"parent={team.card('1.2')['id']}", f"parent={other}")
    out, code = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2.1") and code == ""


def test_a_backslash_is_an_edit_too(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    card = team.card("1.2")
    card["body"] = card["body"].replace("Sub 1.2.1", "Sub \\1.2.1")
    out, _ = _list(team, capsys)
    assert "[KEEP]" in _row(out, "1.2") and "text" in _row(out, "1.2")


def test_another_plan_since_the_list_and_nothing_goes(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    """The same cards would still go, but not by the plan that was reviewed."""
    _, code = _list(team, capsys)
    _replan(team.a, _plan(FULL, RENDER, ("1.4", "Export", [])))
    git(team.a, "push", "-q", "origin", "main")
    assert _clean(team, f"--delete={code}") == 1
    assert _deletes(team) == []


def test_the_reasons_have_one_order(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    names = [f"Field {n}" for n in range(8)]
    for name in reversed(names):
        _touch_field(name, "x")(team, team.card("1.2.1"))
    row = _row(_list(team, capsys)[0], "1.2.1").splitlines()
    said = [line.split(",")[0].rpartition(" in ")[2] for line in row if "not the mirror's" in line]
    assert said == [name.casefold() for name in names]


@pytest.mark.parametrize(
    ("time", "goes"), [("11:59", False), ("12:00", False), ("12:01", True)], ids=str
)
def test_a_round_from_before_the_new_unit_is_the_old_ones(
    team: Team, capsys: pytest.CaptureFixture[str], time: str, goes: bool
) -> None:
    """1.2.1 went to other work the same day, at 12:00."""
    _reuse_number(team)
    _history(team.a).write_text(ROUND.replace("10:00", time))
    commit(team.a, "review")
    git(team.a, "push", "-q", "origin", "main")
    out, _ = _list(team, capsys)
    assert ("[DELETE]" in _row(out, "1.2.1")) is goes


# ── the order to delete ──────────────────────────────────────────────────────


def test_with_the_code_exactly_the_listed_cards_go(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    gone = [team.card(i)["id"] for i in ("1.2", "1.2.1")]
    rest = set(team.gh.items) - set(gone)
    _, code = _list(team, capsys)
    assert _clean(team, f"--delete={code}") == 0
    assert "2 card(s) deleted" in capsys.readouterr().out
    assert set(team.gh.items) == rest
    assert not any((team.a / MAP / f"{item}.json").exists() for item in gone)
    assert team.sync(team.a) == 0
    assert set(team.gh.items) == rest


@pytest.mark.parametrize(
    "touch",
    [
        _touch("assignees", ["ana"]),
        _touch("body", "Ana: keep"),
        _touch_field("Area", "Core"),
    ],
    ids=["assignee", "text", "value"],
)
@pytest.mark.parametrize("plan_id", ["1.2", "1.2.1"])
def test_anything_changed_since_the_list_and_nothing_goes(
    team: Team, capsys: pytest.CaptureFixture[str], touch: Touch, plan_id: str
) -> None:
    _, code = _list(team, capsys)
    touch(team, team.card(plan_id))
    assert _clean(team, f"--delete={code}") == 1
    assert "changed since" in capsys.readouterr().err
    assert _deletes(team) == []


def test_a_wrong_code_deletes_nothing(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    assert _clean(team, "--delete=000000000000") == 1
    assert _deletes(team) == []
    assert "make project-clean" in capsys.readouterr().err


@pytest.mark.parametrize("code", ["", "yes", "all", "00000000000", "zzzzzzzzzzzz"])
def test_a_malformed_code_is_a_usage_error(team: Team, code: str) -> None:
    with pytest.raises(SystemExit) as stop:
        _clean(team, f"--delete={code}")
    assert stop.value.code == 2
    assert team.gh.calls == []


def test_a_card_touched_during_the_deletion_stops_it(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    _, code = _list(team, capsys)
    team.gh.before_delete = lambda item: item.__setitem__("assignees", ["ana"])
    assert _clean(team, f"--delete={code}") == 1
    assert _deletes(team) == []
    assert "0 of 2" in capsys.readouterr().err


def test_a_refusal_by_github_stops_it(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    _, code = _list(team, capsys)
    team.gh.fail_delete = True
    assert _clean(team, f"--delete={code}") == 1
    err = capsys.readouterr().err
    assert "403" in err and "0 of 2" in err
    assert len(_deletes(team)) == 1


def test_never_beside_a_running_sync(team: Team, capsys: pytest.CaptureFixture[str]) -> None:
    team.monkeypatch.chdir(team.a)
    with project_sync.one_run(team.a):
        assert _clean(team) == 1
    assert "another project-sync is running" in capsys.readouterr().err


# ── the command ──────────────────────────────────────────────────────────────


def test_without_a_project_it_does_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    gh = FakeGitHub()
    assert project_clean.main([], runner=gh) == 0
    assert gh.calls == []


def test_outside_git_everything_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "solo"
    root.mkdir()
    _write_plan(root, _plan(FULL))
    (root / "harness.toml").write_text('[project]\nowner = "acme"\nnumber = 7\n')
    monkeypatch.chdir(root)
    gh = FakeGitHub()
    assert project_sync.main([], runner=gh) == 0
    _write_plan(root, _plan(FULL[:1]))
    assert project_sync.main([], runner=gh) == 0
    capsys.readouterr()
    assert project_clean.main([], runner=gh) == 0
    out = capsys.readouterr().out
    assert "[KEEP]" in _row(out, "1.1.2") and not RE_CODE.search(out)


def test_make_target(tmp_path: Path) -> None:
    res = _make(_make_project(tmp_path), "project-clean")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "no [project] in harness.toml" in res.stdout + res.stderr


def test_the_gates_never_run_it() -> None:
    gates = (Path(project_sync.__file__).parent / "review_with_codex.sh").read_text()
    assert "project_clean" not in gates and "project-clean" not in gates


def test_a_card_from_before_the_test_command_keeps_its_fingerprint(
    team: Team, capsys: pytest.CaptureFixture[str]
) -> None:
    """The clone now writes `uv run pytest` in its cards (a Python project): a card it
    wrote before, and nobody touched, is still proven by what it wrote then."""
    card = team.card("1.2.1")
    assert "uv run" not in card["body"]
    path = team.a / MAP / f"{card['id']}.json"
    digest = project_sync.fingerprint(card["title"], card["body"], card["values"])
    entry = {**json.loads(path.read_text()), "digest": digest, "superseded": True}
    path.write_text(json.dumps({**entry, "planned": True}))
    (team.a / "pyproject.toml").write_text('[project]\nname = "shop"\n')
    out, _ = _list(team, capsys)
    assert "[DELETE]" in _row(out, "1.2.1") and "no fingerprint" not in _row(out, "1.2.1")
