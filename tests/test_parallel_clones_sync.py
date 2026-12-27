"""Two clones of a pair mirror the same phase (step 12b): no advance of the phase card is lost.

The card of a phase is the only one both lines write. Each checkout sees only its own
line until a merge brings the other one, so a sync must add to the card, never replace
what the other clone put there. Real git clones and the fake GitHub of test_project_sync.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from test_project_sync import PROJECT_TOML, FakeGitHub, TaskSpec, _write_plan
from test_project_sync_team import Plan, Team, commit, git, set_status

A_BRANCH, B_BRANCH = "feat/1.1-greet", "feat/1.3-part"


def _task(tid: str, title: str, subtasks: int) -> TaskSpec:
    return (tid, title, [(f"{tid}.{n}", "pending", []) for n in range(1, subtasks + 1)])


def _plan(first: int, third: int) -> Plan:
    """A phase with 1.1 of <first> subtasks and 1.3 of <third>."""
    return {"01": ("Greetings", [_task("1.1", "Greet", first), _task("1.3", "Part", third)])}


def _pair(tmp: Path, monkeypatch: pytest.MonkeyPatch, first: int = 1, third: int = 1) -> Team:
    origin, seed = tmp / "origin.git", tmp / "seed"
    git(tmp, "init", "-q", "--bare", "-b", "main", str(origin))
    seed.mkdir()
    _write_plan(seed, _plan(first, third))
    (seed / "harness.toml").write_text(PROJECT_TOML)
    git(seed, "init", "-q", "-b", "main")
    commit(seed, "plan")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "-q", "origin", "main")
    team = Team(tmp, origin, tmp / "A", tmp / "B", FakeGitHub(page_size=100), monkeypatch)
    for root, branch in ((team.a, A_BRANCH), (team.b, B_BRANCH)):
        git(tmp, "clone", "-q", str(origin), str(root))
        git(root, "checkout", "-q", "-b", branch)
    assert team.sync(team.a) == 0
    return team


def _done(root: Path, *sids: str) -> None:
    for sid in sids:
        set_status(root, sid, "done")
    commit(root, f"feat: {sids[-1]}")


def _phase(team: Team) -> tuple[str, str, list[str]]:
    """(Status, Subtasks, ticked tasks) of the phase card."""
    card = team.card("01")
    ticked = [line[6:] for line in card["body"].splitlines() if line.startswith("- [x] ")]
    return card["values"]["Status"], card["values"]["Subtasks"], ticked


BOTH = ["1.1 Greet", "1.3 Part"]


@pytest.mark.parametrize("order", ["ab", "ba"])
def test_the_advance_of_both_lines_is_on_the_phase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, order: str
) -> None:
    team = _pair(tmp_path, monkeypatch)
    _done(team.a, "1.1.1")
    _done(team.b, "1.3.1")
    for who in order:
        assert team.sync(getattr(team, who)) == 0
    assert _phase(team) == ("In review", "2/2", BOTH) or _phase(team) == (
        "In progress",
        "2/2",
        BOTH,
    )
    team.gh.calls.clear()
    assert team.sync(team.a) == 0 and team.sync(team.b) == 0
    assert team.gh.writes == []  # no ping-pong


def test_a_line_with_more_done_keeps_what_the_other_ticked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    team = _pair(tmp_path, monkeypatch, first=1, third=3)
    _done(team.a, "1.1.1")
    assert team.sync(team.a) == 0
    _done(team.b, "1.3.1", "1.3.2")
    assert team.sync(team.b) == 0
    assert _phase(team) == ("In progress", "3/4", ["1.1 Greet"])


def test_the_loser_of_two_syncs_at_once_puts_its_advance_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GitHub has no compare-and-swap: B read the card before A wrote it, and wrote after."""
    team = _pair(tmp_path, monkeypatch)
    card = team.card("01")
    before = (card["body"], dict(card["values"]))
    _done(team.a, "1.1.1")
    assert team.sync(team.a) == 0
    card["body"], card["values"] = before  # what B's write leaves of A's
    _done(team.b, "1.3.1")
    assert team.sync(team.b) == 0
    assert team.sync(team.a) == 0
    assert _phase(team)[1:] == ("2/2", BOTH)


def test_a_task_opened_again_is_unticked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The checkout sees part of the task done: its word beats an old tick."""
    team = _pair(tmp_path, monkeypatch, first=1, third=3)
    _done(team.a, "1.1.1")
    assert team.sync(team.a) == 0
    card = team.card("01")
    card["body"] = card["body"].replace("- [ ] 1.3 Part", "- [x] 1.3 Part")
    _done(team.b, "1.3.1", "1.3.2")
    assert team.sync(team.b) == 0
    assert "1.3 Part" not in _phase(team)[2]


def test_a_line_without_the_specs_of_the_other_adds_its_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real shape of a pair: the subtasks of a line are only on its own branch."""
    team = _pair(tmp_path, monkeypatch, first=0, third=0)
    _write_plan(team.a, {"01": ("Greetings", [_task("1.1", "Greet", 2), _task("1.3", "Part", 0)])})
    _write_plan(team.b, {"01": ("Greetings", [_task("1.1", "Greet", 0), _task("1.3", "Part", 1)])})
    _done(team.a, "1.1.1", "1.1.2")
    _done(team.b, "1.3.1")
    assert team.sync(team.a) == 0
    assert team.sync(team.b) == 0
    assert _phase(team)[1:] == ("2/2", BOTH)  # never fewer than the card had
    team.gh.calls.clear()
    assert team.sync(team.a) == 0 and team.sync(team.b) == 0
    assert team.gh.writes == []


@pytest.mark.parametrize("fails", [None, 1, 2])  # no write, the checklist's, the count's
def test_a_checkout_further_back_still_ticks_and_moves_nothing_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fails: int | None
) -> None:
    team = _pair(tmp_path, monkeypatch)
    _done(team.a, "1.1.1")
    assert team.sync(team.a) == 0
    team.card("01")["values"]["Status"] = "In review"
    tasks = [_task("1.1", "Greet", 1), _task("1.3", "Part", 1), _task("1.4", "Wave", 1)]
    _write_plan(team.b, {"01": ("Greetings", tasks)})  # 1.4 is pending: B is in progress
    _done(team.b, "1.3.1")
    if fails:
        team.gh.fail_at_write = len(team.gh.writes) + fails  # the phase goes first
        assert team.sync(team.b) == 1
        team.gh.fail_at_write = None
    assert team.sync(team.b) == 0
    assert _phase(team) == ("In review", "2/3", BOTH)
