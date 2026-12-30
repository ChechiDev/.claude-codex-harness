"""The Started date of a subtask's card (user decision, 2026-12-29): the day its work
really began, from the repository: its first gate round (progress/review_history/) or
its first commit, whichever came first. Its task never starts later than it.
"""

from __future__ import annotations

from pathlib import Path

import project_sync
import pytest
from test_project_sync import (
    FakeGitHub,
    TaskSpec,
    _git,
    _run,
    _write_plan,
    _write_plan_sync,
)
from test_project_sync import project as project  # the fixture
from test_project_sync_team import A_BRANCH, MAP, Team, git, make_team

PARSER: TaskSpec = (
    "1.1",
    "Parser",
    [("1.1.1", "done", []), ("1.1.2", "in_progress", []), ("1.1.3", "pending", [])],
)


def _round(root: Path, name: str, *stamps: str) -> None:
    folder = root / "progress/review_history"
    folder.mkdir(parents=True, exist_ok=True)
    rows = [f"## Round {n}: plan gate, PLAN_APPROVED ({s})\n" for n, s in enumerate(stamps, 1)]
    (folder / f"{name}.md").write_text(f"# Review history: {name}\n\n" + "\n".join(rows))


@pytest.fixture
def repo(project: Path) -> Path:
    """1.1 on its branch: 1.1.1 closed on Nov 5 (its only commit), 1.1.2 under way."""
    _write_plan(project, {"01": ("Foundations", [PARSER])})
    _git(project, "init", "-q", "-b", "main")
    _git(project, "add", "-A")
    _git(project, "commit", "-q", "-m", "chore: plan", date="2026-11-01T09:00:00")
    _git(project, "checkout", "-q", "-b", A_BRANCH)
    (project / "a.txt").write_text("a")
    _git(project, "add", "a.txt")
    _git(project, "commit", "-q", "-m", "feat: lexer [1.1.1]", date="2026-11-05T10:00:00")
    return project


def test_a_closed_subtask_starts_with_its_first_gate_round(repo: Path) -> None:
    _round(repo, "1.1.1", "2026-11-03 18:00", "2026-11-04 09:00")
    gh = FakeGitHub()
    assert _run(gh) == 0
    values = gh.one("1.1.1")["values"]
    assert (values["Started"], values["Finished"]) == ("2026-11-03", "2026-11-05")


def test_without_gate_rounds_it_is_its_first_commit(repo: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert gh.one("1.1.1")["values"]["Started"] == "2026-11-05"


def test_a_subtask_under_way_has_it_before_any_commit(repo: Path) -> None:
    _round(repo, "1.1.2", "2026-11-06 08:00")
    gh = FakeGitHub()
    assert _run(gh) == 0
    values = gh.one("1.1.2")["values"]
    assert values["Started"] == "2026-11-06" and "Finished" not in values


def test_a_subtask_under_way_with_no_trace_has_none(repo: Path) -> None:
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert "Started" not in gh.one("1.1.2")["values"]


def test_a_planned_subtask_has_none(repo: Path) -> None:
    _round(repo, "1.1.3", "2026-11-02 08:00")
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert "Started" not in gh.one("1.1.3")["values"]


def test_the_task_and_its_phase_start_no_later_than_the_subtask(repo: Path) -> None:
    _round(repo, "1.1.1", "2026-11-03 18:00")
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert gh.one("1.1")["values"]["Started"] == "2026-11-03"
    assert gh.one("01")["values"]["Started"] == "2026-11-03"


def test_a_date_git_cannot_hold_is_ignored(repo: Path) -> None:
    _round(repo, "1.1.1", "2026-13-45 18:00")
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert gh.one("1.1.1")["values"]["Started"] == "2026-11-05"


def test_a_reused_id_starts_with_its_own_work(repo: Path) -> None:
    """Another unit had the id 1.1.1 and closed on Oct 2: its rounds are not this one's."""
    _git(repo, "checkout", "-q", "--orphan", "old")
    index = repo / "feature_list.json"
    index.write_text(index.read_text().replace("Sub 1.1.1", "Another"))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: old [1.1.1]", date="2026-10-02T10:00:00")
    _git(repo, "checkout", "-q", A_BRANCH)
    _git(repo, "merge", "-q", "--allow-unrelated-histories", "-s", "ours", "-m", "join", "old")
    _round(repo, "1.1.1", "2026-10-01 09:00", "2026-11-04 09:00")
    gh = FakeGitHub()
    assert _run(gh) == 0
    values = gh.one("1.1.1")["values"]
    assert (values["Started"], values["Finished"]) == ("2026-11-04", "2026-11-05")


def test_the_next_sync_fills_the_ones_already_closed(repo: Path) -> None:
    _round(repo, "1.1.1", "2026-11-03 18:00")
    gh = FakeGitHub()
    assert _run(gh) == 0
    del gh.one("1.1.1")["values"]["Started"]  # as the earlier release left it
    assert _run(gh) == 0
    assert gh.one("1.1.1")["values"]["Started"] == "2026-11-03"
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.writes == []


def test_another_clone_fills_it_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The card is of A's branch; B, on main after the merge, only fills what is empty."""
    team: Team = make_team(tmp_path, monkeypatch)
    team.start_a()
    del team.card("1.1.1")["values"]["Started"]
    git(team.b, "fetch", "-q", "origin")
    git(team.b, "checkout", "-q", "-b", "feat/1.2-graph", f"origin/{A_BRANCH}")
    assert team.sync(team.b) == 0
    assert team.card("1.1.1")["values"]["Started"]
    assert list((team.b / MAP).glob("*.json"))


def test_another_clone_never_fills_a_date_before_the_task_under_way(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """1.1 is A's and not closed: only A may move its date back, so B waits."""
    team: Team = make_team(tmp_path, monkeypatch)
    team.start_a()
    del team.card("1.1.1")["values"]["Started"]
    team.card("1.1")["values"]["Started"] = "2027-01-01"
    git(team.b, "fetch", "-q", "origin")
    git(team.b, "checkout", "-q", "-b", "feat/1.2-graph", f"origin/{A_BRANCH}")
    assert team.sync(team.b) == 0
    assert "Started" not in team.card("1.1.1")["values"]
    assert team.sync(team.a) == 0
    first = team.card("1.1.1")["values"]["Started"]
    assert team.card("1.1")["values"]["Started"] == first < "2027"


def test_the_only_commit_of_an_id_can_be_another_units(repo: Path) -> None:
    """1.1.1 is done, but its own close was squashed under another subject."""
    index = repo / "feature_list.json"
    kept = index.read_text()
    index.write_text(kept.replace("Sub 1.1.2", "Another"))
    _git(repo, "commit", "-qam", "feat: another [1.1.2]", date="2026-10-02T10:00:00")
    index.write_text(kept)
    spec = repo / "docs/plan/phase-01-p01/1.1.2-s.md"
    spec.write_text(spec.read_text().replace("status: in_progress", "status: done"))
    _write_plan_sync(repo)
    _git(repo, "commit", "-qam", "feat: squashed", date="2026-11-07T10:00:00")
    _round(repo, "1.1.2", "2026-10-01 09:00", "2026-11-06 08:00")
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert gh.one("1.1.2")["values"]["Started"] == "2026-11-06"


def test_the_day_an_id_is_reused_is_told_by_the_hour(repo: Path) -> None:
    """The other unit closed on Nov 5 at 10:00; this one's first round is that afternoon."""
    index = repo / "feature_list.json"
    kept = index.read_text()
    index.write_text(kept.replace("Sub 1.1.1", "Another"))
    _git(repo, "commit", "-q", "--amend", "-am", "feat: other [1.1.1]", date="2026-11-05T10:00:00")
    index.write_text(kept)
    _git(repo, "commit", "-qam", "feat: lexer [1.1.1]", date="2026-11-06T10:00:00")
    _round(repo, "1.1.1", "2026-11-04 09:00", "2026-11-05 16:00")
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert gh.one("1.1.1")["values"]["Started"] == "2026-11-05"


def test_with_no_trace_of_its_own_it_has_no_date(repo: Path) -> None:
    """As before, and no gate round either: the other unit's day is not told."""
    index = repo / "feature_list.json"
    kept = index.read_text()
    index.write_text(kept.replace("Sub 1.1.1", "Another"))
    _git(repo, "commit", "-q", "--amend", "-am", "feat: other [1.1.1]", date="2026-10-02T10:00:00")
    index.write_text(kept)
    _git(repo, "commit", "-qam", "feat: squashed", date="2026-11-07T10:00:00")
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert "Started" not in gh.one("1.1.1")["values"]


@pytest.mark.parametrize("shallow", [True, False], ids=["shallow", "whole"])
@pytest.mark.parametrize("tagged", [True, False], ids=["a-later-one", "none"])
def test_a_shallow_clone_never_moves_a_date_forward_nor_clears_it(
    repo: Path, monkeypatch: pytest.MonkeyPatch, shallow: bool, tagged: bool
) -> None:
    """Its history may lack the first commits: a full clone knew better."""
    if not tagged:
        _git(repo, "commit", "-q", "--amend", "-m", "feat: squashed", date="2026-10-05T10:00:00")
    gh = FakeGitHub()
    assert _run(gh) == 0
    gh.one("1.1.1")["values"]["Started"] = "2026-01-02"
    real = project_sync.GitFacts._run

    def run(self: project_sync.GitFacts, *args: str) -> str | None:
        asked = "--is-shallow-repository" in args
        return "true\n" if asked and shallow else real(self, *args)

    monkeypatch.setattr(project_sync.GitFacts, "_run", run)
    assert _run(gh) == 0
    assert (gh.one("1.1.1")["values"].get("Started") == "2026-01-02") is shallow


@pytest.mark.parametrize("shallow", [True, False], ids=["shallow", "whole"])
@pytest.mark.parametrize("ahead", [True, False], ids=["a-later-one", "none"])
def test_a_shallow_clone_leaves_the_date_of_a_planned_task_too(
    repo: Path, monkeypatch: pytest.MonkeyPatch, shallow: bool, ahead: bool
) -> None:
    """1.1 has its branch and no subtask started: its date is its branch's first commit."""
    subs: list[tuple[str, str, list[str]]] = [("1.1.1", "pending", [])]
    _write_plan(repo, {"01": ("Foundations", [("1.1", "Parser", subs)])})
    _git(repo, "commit", "-q", "--amend", "-am", "plan: 1.1", date="2026-11-05T10:00:00")
    if not ahead:
        _git(repo, "branch", "-q", "-f", "main", "HEAD")
    gh = FakeGitHub()
    assert _run(gh) == 0
    values = gh.one("1.1")["values"]
    assert values["Status"] == "Planned"
    assert values.get("Started") == ("2026-11-05" if ahead else None)
    values["Started"] = "2026-01-02"  # a full clone saw its first commit
    real = project_sync.GitFacts._run

    def run(self: project_sync.GitFacts, *args: str) -> str | None:
        asked = "--is-shallow-repository" in args
        return "true\n" if asked and shallow else real(self, *args)

    monkeypatch.setattr(project_sync.GitFacts, "_run", run)
    assert _run(gh) == 0
    assert (gh.one("1.1")["values"].get("Started") == "2026-01-02") is shallow


def test_a_stale_branch_with_the_id_of_another_unit_does_not_count(repo: Path) -> None:
    """1.1.2 is under way; some old branch closed other work under that number."""
    _git(repo, "checkout", "-q", "-b", "stale", "main")
    index = repo / "feature_list.json"
    index.write_text(index.read_text().replace("Sub 1.1.2", "Another"))
    _git(repo, "commit", "-qam", "feat: another [1.1.2]", date="2026-10-02T10:00:00")
    _git(repo, "checkout", "-q", A_BRANCH)
    _round(repo, "1.1.2", "2026-11-06 08:00")
    gh = FakeGitHub()
    assert _run(gh) == 0
    assert gh.one("1.1.2")["values"]["Started"] == "2026-11-06"
    assert gh.one("1.1")["values"]["Started"] == "2026-11-05"


def test_another_clone_moves_a_finished_task_back_to_its_first_subtask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """1.1 is closed on A's branch; B carries it and fills 1.1.1's empty date."""
    team: Team = make_team(tmp_path, monkeypatch)
    team.start_a()
    (team.a / "progress/task_close_1.1.md").write_text("**Verdict:** TASK_CLOSE_APPROVED\n")
    git(team.a, "add", "-A")
    git(team.a, "commit", "-qm", "close 1.1")
    git(team.a, "push", "-q", "origin", A_BRANCH)
    team.gh.prs.clear()
    del team.card("1.1.1")["values"]["Started"]
    team.card("1.1")["values"]["Started"] = "2027-01-01"  # as the earlier release had it
    git(team.b, "fetch", "-q", "origin")
    git(team.b, "checkout", "-q", "-b", "feat/1.2-graph", f"origin/{A_BRANCH}")
    assert team.sync(team.b) == 0
    first = team.card("1.1.1")["values"]["Started"]
    assert team.card("1.1")["values"]["Started"] == first
