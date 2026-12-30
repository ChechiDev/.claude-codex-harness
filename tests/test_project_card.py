"""The text of a Project card (lib/_project_card.py): what a task or subtask does in
plain words, its files with links, when it is done, how to try it, what it depends on,
how its reviews went, its links, layer, risk and changelog line.

Deterministic and 0 tokens: the plain words are written by claude-planner in the spec
(`- plain:`, `- done_when:`, `- try_it:`); a spec without them falls back to its own
description and criteria. Real git repositories; GitHub is the fake of
test_project_sync: nothing reaches the network.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any

import _project_card as card
import project_sync
import pytest
from test_project_sync import BASIC, PROJECT_TOML, FakeGitHub, _write_plan, _write_plan_sync
from test_project_sync_delete import _ids, _plan, _replan
from test_project_sync_team import A_BRANCH, MAP, Team, commit, git, make_team

SPEC = "docs/plan/phase-01-p01/1.1.1-s.md"
PHASE = "docs/plan/phase-01-p01.md"
URL = "https://github.com/acme/shop"
HISTORY = """# Review history: 1.1.1

## Round 1: plan gate, PLAN_APPROVED (2026-12-01 09:00)

### Plan review

## Round 1: code gate, CHANGES_REQUESTED (2026-12-01 10:00)

### Code review — subtask 1.1.1

**Verdict:** CHANGES_REQUESTED

#### Summary
- **The parser** accepts an empty file (`src/app/parser.py:12`). It must refuse it.
- Another reason.

#### Requested changes
1. Refuse an empty file.

## Round 2: code gate, APPROVED (2026-12-01 11:00)

### Code review
"""


# ── the spec's plain words ───────────────────────────────────────────────────


def test_the_planner_words_are_read_from_the_spec() -> None:
    text = (
        "# 1.1.1 Parser\n- status: pending\n- plain: Reads the map file.\n"
        "- done_when: A wrong map is refused.\n- try_it: Run `make run`.\n"
        "- files:\n  - src/a.py\n- acceptance:\n  - AC1 | refuses | tests/acceptance/t.py\n"
        "\n## Description\nTechnical.\n"
    )
    assert card.words(text) == card.Words(
        "Reads the map file.", "A wrong map is refused.", "Run `make run`."
    )


def test_an_older_spec_falls_back_to_its_first_description_paragraph() -> None:
    text = "# 1.1.1 P\n- status: done\n\n## Description\n\nReads a\nmap file.\n\nMore detail.\n"
    assert card.words(text) == card.Words("Reads a map file.", "", "")
    assert card.words("# 1.1.1 P\n- status: done\n") == card.Words("", "", "")
    assert card.words("") == card.Words("", "", "")


# ── how the reviews went ─────────────────────────────────────────────────────


def test_a_rejection_keeps_its_first_reason_in_one_sentence() -> None:
    found = card.reviews(HISTORY, "1.1.1")
    assert [r.gate for r in found] == ["plan", "code", "code"]
    assert [r.rejected for r in found] == [False, True, False]
    assert found[1].reason == "The parser accepts an empty file (src/app/parser.py:12)."


def test_a_rejection_without_summary_uses_its_requested_changes() -> None:
    text = (
        "## Round 1: code gate, CHANGES_REQUESTED (2026-12-01 10:00)\n\n### R\n\n"
        "#### Requested changes\n1. Name the file in the error\n"
    )
    assert card.reviews(text, "1.1.1")[0].reason == "Name the file in the error"
    bare = "## Round 1: code gate, CHANGES_REQUESTED (2026-12-01 10:00)\n"
    assert card.reviews(bare, "1.1.1")[0].reason == ""


# ── the repository's web address ─────────────────────────────────────────────


@pytest.mark.parametrize(
    ("remote", "url"),
    [
        ("git@github.com:acme/shop.git", URL),
        ("https://github.com/acme/shop.git", URL),
        ("https://github.com/acme/shop", URL),
        ("ssh://git@github.com/acme/shop.git", URL),
        ("ssh://git@ssh.github.com:443/acme/shop.git", URL),
        ("https://ana:ghp_secretsecret@github.com/acme/shop.git", URL),  # never leaks
        ("https://ghe.corp.example:8443/acme/shop.git", "https://ghe.corp.example:8443/acme/shop"),
        ("/srv/git/shop.git", None),
        ("../origin.git", None),
        ("git@work:acme/shop.git", None),  # an ssh alias: not a web host
        ("https://github.com/acme/shop/extra", None),
        ("https://github.com:secret/acme/shop.git", None),  # not a port: a misplaced secret
        ("https://github.com:99999/acme/shop.git", None),
        ("https://github.com:01234567/acme/shop.git", None),
        ("https://[bad/acme/shop.git", None),
        ("https://github.com/acme/sh op.git", None),
        ("", None),
    ],
)
def test_the_web_address_comes_from_origin(remote: str, url: str | None) -> None:
    assert card.web_url(remote) == url


# ── the cards, through the sync ──────────────────────────────────────────────


@pytest.fixture
def team(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Team:
    return make_team(tmp_path, monkeypatch)


def _edit(root: Path, rel: str, old: str, new: str) -> None:
    path = root / rel
    text = path.read_text()
    assert old in text, (old, text)
    path.write_text(text.replace(old, new, 1))


def _worded(root: Path) -> None:
    """Task 1.1 and its subtask with the planner's words, a risk and a dependency."""
    _edit(
        root,
        SPEC,
        "- depends: none\n",
        "- depends: none\n- risk: high\n- plain: Reads the map @ana gives you.\n"
        "- done_when: A map with an error is refused, naming the line.\n"
        "- try_it: Open a broken map and read the message.\n",
    )
    _edit(root, "docs/plan/phase-01-p01/1.2.1-s.md", "- depends: none", "- depends: 1.1.1")
    _edit(
        root,
        PHASE,
        "## 1.1 Parser\n- layer: domain\n- goal: g.\n",
        "## 1.1 Parser\n- layer: domain\n- goal: g.\n- plain: Lets you load your own maps.\n"
        "- done_when: Every valid map loads.\n- try_it: Load a map.\n",
    )
    _write_plan_sync(root)


def _remote(root: Path) -> None:
    """origin as GitHub for the links; git itself keeps talking to the local origin."""
    local = git(root, "remote", "get-url", "origin").strip()
    git(root, "config", f"url.{local}.insteadOf", f"{URL}.git")
    git(root, "config", "remote.origin.url", f"{URL}.git")


def _body(team: Team, plan_id: str) -> str:
    return str(team.card(plan_id)["body"])


def _close_a(team: Team) -> str:
    """A closes 1.1.1 on its branch (not pushed); the close commit."""
    git(team.a, "checkout", "-q", "-b", A_BRANCH)
    _worded(team.a)
    _edit(team.a, SPEC, "- status: pending", "- status: done")
    _write_plan_sync(team.a)
    source = team.a / "src/app/m111.py"
    source.parent.mkdir(parents=True)
    source.write_text("x = 1\n")
    doc = team.a / "docs/reference/1.1.1-s.md"
    doc.parent.mkdir(parents=True)
    doc.write_text("# Parser\n")
    history = team.a / "progress/review_history"
    history.mkdir(parents=True)
    (history / "1.1.1.md").write_text(HISTORY)
    commit(team.a, "feat: parser [1.1.1]")
    return git(team.a, "rev-parse", "HEAD").strip()


def test_a_planned_card_explains_itself(team: Team) -> None:
    _worded(team.a)
    commit(team.a, "plan: words")
    git(team.a, "push", "-q", "origin", "main")
    _remote(team.a)
    assert team.sync(team.a) == 0
    body = _body(team, "1.1.1")
    assert body.startswith("Subtask 1.1.1 of task 1.1.\n")
    assert "**What it does**\nReads the map @\u2060ana gives you." in body  # nobody notified
    assert "**Done when**\nA map with an error is refused, naming the line." in body
    assert "**How to try it**\nOpen a broken map and read the message." in body
    assert "- `src/app/m111.py`" in body  # not written yet: a link would be a 404
    assert "**Depends on:** nothing" in body
    assert "**Unblocks:** 1.2.1 Sub 1.2.1" in body
    assert "**Layer:** domain · **Risk:** high" in body
    assert "**How it went:**" not in body  # no review yet
    assert body.endswith(" -->")
    task = _body(team, "1.1")
    assert "**What it does**\nLets you load your own maps." in task
    assert "**Done when**\nEvery valid map loads." in task
    assert "**How to try it**\nLoad a map." in task
    assert "**Unblocks:** 1.2 Graph" in task
    assert "- [ ] 1.1.1 Sub 1.1.1" in task
    assert "**Depends on:** 1.1 Parser" in _body(team, "1.2")
    assert "**What it does**" not in _body(team, "01")  # a phase keeps its card


def test_a_spec_without_the_words_still_gets_a_card(team: Team) -> None:
    path = team.a / SPEC
    path.write_text(path.read_text() + "\n## Description\nParses the map.\n")
    _write_plan_sync(team.a)
    assert team.sync(team.a) == 0
    body = _body(team, "1.1.1")
    assert "**What it does**\nParses the map." in body
    assert "**Done when**\n- works" in body  # its acceptance criteria
    assert "**How to try it**\nIts acceptance tests: `tests/acceptance/test_1.1.1.py`" in body
    assert "**What it does**\ng." in _body(team, "1.1")  # the task's goal


def test_links_wait_for_the_push_and_pin_the_close_commit(team: Team) -> None:
    sha = _close_a(team)
    _remote(team.a)
    assert team.sync(team.a) == 0
    body = _body(team, "1.1.1")
    assert "/blob/" not in body and "/commit/" not in body  # not on GitHub yet: 404
    git(team.a, "push", "-q", "origin", A_BRANCH)
    team.gh.prs.append({"number": 5, "headRefName": A_BRANCH, "state": "OPEN"})
    assert team.sync(team.a) == 0
    body = _body(team, "1.1.1")
    assert f"- [`src/app/m111.py`]({URL}/blob/{sha}/src/app/m111.py)" in body
    assert f"[commit {sha[:7]}]({URL}/commit/{sha})" in body
    assert f"[PR #5]({URL}/pull/5)" in body
    assert f"[reference doc]({URL}/blob/{sha}/docs/reference/1.1.1-s.md)" in body
    assert "**How it went:** Codex asked for changes 1 time" in body
    assert "- code gate, round 1: The parser accepts an empty file" in body
    task = _body(team, "1.1")
    assert f"- [`src/app/m111.py`]({URL}/blob/{sha}/src/app/m111.py)" in task
    assert "- code gate of 1.1.1, round 1: The parser accepts" in task
    team.gh.calls.clear()
    assert team.sync(team.a) == 0
    assert team.gh.writes == []  # idempotent


def test_an_approval_at_the_first_try_says_so(team: Team) -> None:
    _close_a(team)
    history = team.a / "progress/review_history/1.1.1.md"
    history.write_text("## Round 1: code gate, APPROVED (2026-12-01 10:00)\n")
    assert team.sync(team.a) == 0
    assert "**How it went:** Codex asked for no changes" in _body(team, "1.1.1")


def test_no_web_remote_no_links(team: Team) -> None:
    _close_a(team)
    git(team.a, "push", "-q", "origin", A_BRANCH)
    assert team.sync(team.a) == 0
    body = _body(team, "1.1.1")
    assert "- `src/app/m111.py`" in body and "](" not in body


def test_the_changelog_line_only_once_activated(team: Team) -> None:
    _close_a(team)
    assert team.sync(team.a) == 0
    assert "**Changelog:**" not in _body(team, "1.1")
    (team.a / ".harness").mkdir()
    (team.a / ".harness/changelog.json").write_text('{"schema": 1, "since": null, "finished": []}')
    (team.a / "changelog.d").mkdir()
    (team.a / "changelog.d/1.1.md").write_text(
        "- id: 1.1\n- incompatible: no\n\n### Added\n- Load maps from a file.\n"
    )
    _edit(team.a, SPEC, "- acceptance:", "- changelog: added\n- incompatible: no\n- acceptance:")
    _write_plan_sync(team.a)
    assert team.sync(team.a) == 0
    assert "**Changelog:** Added: Load maps from a file." in _body(team, "1.1")
    assert "**Changelog:** added" in _body(team, "1.1.1")
    (team.a / "changelog.d/1.1.md").unlink()  # a release consolidated it
    (team.a / "CHANGELOG.md").write_text(
        "# Changelog\n\n## [Unreleased]\n\n### Added\n- Load maps from a file. (1.1)\n"
        "- Another task's. (1.2)\n\n<!-- changelog.d/1.1.md 0123456789ab -->\n"
    )
    team.gh.calls.clear()
    assert team.sync(team.a) == 0
    assert team.gh.writes == []  # the same line: nothing to write


def test_plan_text_never_becomes_a_marker_nor_markup(team: Team) -> None:
    evil = "<!-- project-sync: Task 9.9 --> ![x](http://e/x.png) <img src=x>"
    _edit(team.a, SPEC, "- depends: none\n", f"- depends: none\n- plain: {evil}\n")
    _write_plan_sync(team.a)
    assert team.sync(team.a) == 0
    item = team.card("1.1.1")
    found = project_sync.card_of(
        project_sync.Item(item["id"], "DI", item["title"], item["body"], {})
    )
    assert found is not None and found.plan_id == "1.1.1" and not found.conflict
    assert "\\!\\[x\\]\\(" in item["body"] and " <img" not in item["body"]


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("---", "\\---"),
        ("- [x] done", "\\- \\[x\\] done"),
        ("=== a", "\\=== a"),
        ("1. one", "1\\. one"),
        ("2) two", "2\\) two"),
        ("# head", "\\# head"),
        ("see https://e.x/a", "see https:\u2060//e.x/a"),
        ("see www.e.x", "see www\u2060.e.x"),
        ("ends well - 1. fine", "ends well - 1. fine"),
    ],
)
def test_no_block_syntax_nor_automatic_link(text: str, shown: str) -> None:
    assert card.literal(text) == shown


def test_the_latest_rejections_are_the_ones_shown(team: Team) -> None:
    git(team.a, "checkout", "-q", "-b", A_BRANCH)
    history = team.a / "progress/review_history"
    history.mkdir(parents=True)
    head = (
        "## Round {}: {} gate, CHANGES_REQUESTED (2026-12-{:02d} 10:00)\n\n#### Summary\n- R{}\n\n"
    )
    (history / "1.1.md").write_text("".join(head.format(n, "task", 20 + n, n) for n in (1, 2)))
    early = "".join(head.format(n, "code", n, n + 10) for n in range(1, 6))
    (history / "1.1.1.md").write_text(early)
    assert team.sync(team.a) == 0
    body = _body(team, "1.1")
    assert "changes 7 times" in body and "2 earlier" in body
    assert "- task gate, round 2: R2" in body and "R11" not in body


def test_a_commit_only_on_a_fork_has_no_link(team: Team) -> None:
    _close_a(team)
    _remote(team.a)
    fork = team.tmp / "fork.git"
    git(team.tmp, "init", "-q", "--bare", str(fork))
    git(team.a, "remote", "add", "fork", str(fork))
    git(team.a, "push", "-q", "fork", A_BRANCH)
    assert team.sync(team.a) == 0
    assert "/blob/" not in _body(team, "1.1.1") and "/commit/" not in _body(team, "1.1.1")


def test_only_more_links_retouch_another_persons_card() -> None:
    plain = "x\n- `a.py`\n\n**Layer:** domain"
    linked = (
        "x\n- [`a.py`](https://h.x/a)\n\n**Links:** [commit 1](https://h.x/c)\n\n**Layer:** domain"
    )
    assert card.same_story(linked, plain)  # this clone knows less: nothing to write
    assert not card.same_story(plain, linked)  # it knows more: the links are added
    assert card.same_story(linked, linked.replace("h.x/a", "h.x/b"))  # neither: no ping-pong
    assert not card.same_story(linked, linked.replace("domain", "infra"))
    page = "- [`pages/[id].tsx`](https://h.x/p)"
    assert card.same_story(page, "- `pages/[id].tsx`")


def test_no_file_link_without_the_projects_place_in_the_repository(team: Team) -> None:
    class NoPrefix(project_sync.GitFacts):
        def query(self, *args: str) -> str | None:
            return None if "--show-prefix" in args else super().query(*args)

    _remote(team.a)
    team.monkeypatch.chdir(team.a)
    assert card.Web(project_sync.GitFacts()).url and card.Web(NoPrefix()).url is None


def test_a_long_text_is_capped(team: Team) -> None:
    _edit(team.a, SPEC, "- depends: none\n", f"- depends: none\n- plain: {'word ' * 5000}\n")
    _write_plan_sync(team.a)
    assert team.sync(team.a) == 0
    assert len(_body(team, "1.1.1")) < 6000


# ── whose card, with several clones ──────────────────────────────────────────


def _thin(item: dict[str, Any]) -> None:
    """The card as the releases before this text left it."""
    head, marker = item["body"].splitlines()[0], item["body"].splitlines()[-1]
    listed = "".join(f"{r}\n" for r in item["body"].splitlines() if r.startswith("- ["))
    listed = f"{listed}\n" if "Checklist" in item["body"] else ""
    item["body"] = f"{head}\n\n{listed}_{project_sync.NOTICE}_\n{marker}"


def test_an_older_planned_card_gets_its_text_from_any_clone(team: Team) -> None:
    assert team.sync(team.a) == 0
    for plan_id in ("1.2", "1.2.1"):
        _thin(team.card(plan_id))
    git(team.a, "checkout", "-q", "-b", A_BRANCH)  # 1.2 is not A's
    assert team.sync(team.a) == 0
    assert "**What it does**" in _body(team, "1.2")
    assert "**Depends on:**" in _body(team, "1.2.1")
    team.gh.calls.clear()
    assert team.sync(team.a) == 0
    assert team.gh.writes == []


def test_someone_elses_started_card_is_not_retouched(team: Team) -> None:
    assert team.sync(team.a) == 0
    team.card("1.2")["values"]["Status"] = "In progress"
    _thin(team.card("1.2"))
    before = json.dumps(team.card("1.2"), sort_keys=True)
    git(team.a, "checkout", "-q", "-b", A_BRANCH)
    assert team.sync(team.a) == 0
    assert json.dumps(team.card("1.2"), sort_keys=True) == before


def test_a_closed_card_does_not_bounce_between_two_plans(team: Team) -> None:
    """1.1 is merged; B's branch has a new subtask that depends on it, A's does not:
    each sync may rewrite the closed card, and only their Unblocks line differs."""
    _close_a(team)
    (team.a / "progress/task_close_1.1.md").write_text("# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n")
    commit(team.a, "chore: close task 1.1")
    git(team.a, "checkout", "-q", "main")
    git(team.a, "merge", "-q", "--no-ff", A_BRANCH, "-m", f"Merge branch '{A_BRANCH}'")
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    assert team.card("1.1")["values"]["Status"] == "Closed"
    git(team.b, "pull", "-q", "origin", "main")
    git(team.b, "checkout", "-q", "-b", "feat/1.2-graph")
    first = (team.b / "docs/plan/phase-01-p01/1.2.1-s.md").read_text()
    (team.b / "docs/plan/phase-01-p01/1.2.2-s.md").write_text(first.replace("1.2.1", "1.2.2"))
    _write_plan_sync(team.b)
    commit(team.b, "plan: 1.2.2")
    before = _body(team, "1.1.1")
    assert team.sync(team.b) == 0
    assert _body(team, "1.1.1") == before
    team.gh.calls.clear()
    assert team.sync(team.a) == 0
    assert not [c for c in team.gh.writes if any(a.startswith("--body=") for a in c)]


def test_solo_outside_git_has_a_card_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "solo"
    root.mkdir()
    _write_plan(root, BASIC)
    (root / "harness.toml").write_text(PROJECT_TOML)
    monkeypatch.chdir(root)
    gh = FakeGitHub()
    assert project_sync.main([], runner=gh) == 0
    assert "**Done when**\n- works" in gh.one("1.1.2")["body"]


def test_a_title_in_the_checklist_is_no_link_either(team: Team) -> None:
    path = team.a / "docs/plan/phase-01-p01/1.1.1-s.md"
    path.write_text(path.read_text().replace("# 1.1.1 Sub 1.1.1", "# 1.1.1 See https://e.x/a"))
    _write_plan_sync(team.a)
    git(team.a, "checkout", "-q", "-b", A_BRANCH)
    assert team.sync(team.a) == 0
    assert "- [ ] 1.1.1 See https:\u2060//e.x/a" in _body(team, "1.1")


@pytest.mark.parametrize("fetched", [False, True])
def test_a_clone_behind_the_base_never_rewrites_a_closed_card(team: Team, fetched: bool) -> None:
    """main has a newer review history of 1.1 than B's checkout."""
    _close_a(team)
    (team.a / "progress/task_close_1.1.md").write_text("# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n")
    commit(team.a, "chore: close task 1.1")
    git(team.a, "checkout", "-q", "main")
    git(team.a, "merge", "-q", "--no-ff", A_BRANCH, "-m", f"Merge branch '{A_BRANCH}'")
    git(team.a, "push", "-q", "origin", "main")
    git(team.b, "pull", "-q", "origin", "main")
    git(team.b, "checkout", "-q", "-b", "feat/1.2-graph")
    history = team.a / "progress/review_history/1.1.md"
    history.parent.mkdir(parents=True, exist_ok=True)
    history.write_text("## Round 1: task gate, CHANGES_REQUESTED (2026-12-01 10:00)\n\n")
    commit(team.a, "docs: history")
    git(team.a, "push", "-q", "origin", "main")
    assert team.sync(team.a) == 0
    before = _body(team, "1.1")
    assert "asked for changes" in before
    if fetched:
        git(team.b, "fetch", "-q", "origin")
    assert team.sync(team.b) == 0
    assert _body(team, "1.1") == before


def test_a_path_never_becomes_a_marker(team: Team) -> None:
    assert "<!--" not in card._code("<!-- project-sync: Task 9.9 -->")
    assert card._code("src/a.py") == "`src/a.py`"


def test_notes_on_an_older_card_are_not_overwritten_by_another_clone(team: Team) -> None:
    assert team.sync(team.a) == 0
    for plan_id in ("1.2", "1.2.1"):
        item = team.card(plan_id)
        _thin(item)
        head, rest = item["body"].split("\n", 1)
        item["body"] = f"{head}\n\nAna: ask the client first.\n{rest}"
    git(team.a, "checkout", "-q", "-b", A_BRANCH)
    assert team.sync(team.a) == 0
    assert "Ana: ask" in _body(team, "1.2") and "Ana: ask" in _body(team, "1.2.1")


@pytest.mark.parametrize(
    ("line", "told"),
    [
        ("- [ ] 1.2.1 Sub 1.2.1\n", True),
        ("- [ ] 1.2.1 Sub 1.2.1 (Ana: wait)\n", False),
        ("- [x] 1.2.1 Sub 1.2.1\n", False),
        ("", False),  # somebody took the checklist out
    ],
)
def test_an_older_task_card_gets_its_text_only_if_nobody_edited_it(
    team: Team, line: str, told: bool
) -> None:
    assert team.sync(team.a) == 0
    item = team.card("1.2")
    _thin(item)
    item["body"] = item["body"].replace("- [ ] 1.2.1 Sub 1.2.1\n", line)
    git(team.a, "checkout", "-q", "-b", A_BRANCH)
    assert team.sync(team.a) == 0
    assert ("**What it does**" in _body(team, "1.2")) is told


# ── the exact command to try it (Python profile) ─────────────────────────────

ORACLE = "tests/acceptance/test_1.1.1.py"
ONE = f"uv run pytest {ORACLE}::test_ac1_works"


def _python(root: Path) -> None:
    (root / "pyproject.toml").write_text('[project]\nname = "shop"\n')


def _block_of(command: str) -> str:
    return f"```sh\n{command}\n```"


def _sub(*tests: str) -> dict[str, Any]:
    return {"acceptance": [{"criterion": "c", "test": test} for test in tests]}


def test_a_python_card_gives_the_exact_command(team: Team) -> None:
    _python(team.a)
    assert team.sync(team.a) == 0
    assert f"**How to try it**\n{_block_of(ONE)}\n" in _body(team, "1.1.1")
    assert f"**How to try it**\n{_block_of(ONE)}\n" in _body(team, "1.1")


def test_the_command_goes_under_the_manual_steps(team: Team) -> None:
    _python(team.a)
    _worded(team.a)
    assert team.sync(team.a) == 0
    steps = "Open a broken map and read the message."
    assert f"**How to try it**\n{steps}\n\n{_block_of(ONE)}\n" in _body(team, "1.1.1")
    assert f"**How to try it**\nLoad a map.\n\n{_block_of(ONE)}\n" in _body(team, "1.1")


def test_a_c_project_keeps_its_card(team: Team) -> None:
    _python(team.a)
    (team.a / ".harness").mkdir(exist_ok=True)
    (team.a / ".harness/templates.json").write_text('{"set": "templates-c"}')
    assert team.sync(team.a) == 0
    assert f"Its acceptance tests: `{ORACLE}`" in _body(team, "1.1.1")
    assert "uv run" not in _body(team, "1.1.1")


def test_a_tasks_command_holds_every_test_once() -> None:
    subs = [_sub("t/a.py::test_one", "t/a.py::test_two"), _sub("t/a.py::test_one", "t/b.py::t")]
    assert card.try_command(subs) == _block_of(
        "uv run pytest t/a.py::test_one t/a.py::test_two t/b.py::t"
    )


def test_a_whole_file_covers_its_tests() -> None:
    subs = [_sub("t/a.py::test_one", "t/b.py::t"), _sub("t/a.py")]
    assert card.try_command(subs) == _block_of("uv run pytest t/b.py::t t/a.py")


def test_test_names_are_quoted_for_the_shell() -> None:
    names = ["t/a.py::test_x[a b]", "t/a.py::test_x[$(rm -rf ~)`id`]", "t/a.py::test_x['q']"]
    shown = card.try_command([_sub(*names)])
    command = shown.removeprefix("```sh\n").removesuffix("\n```")
    assert "\n" not in command
    assert shlex.split(command) == ["uv", "run", "pytest", *names]


def test_many_names_give_the_files_instead_and_say_so() -> None:
    names = [f"t/a.py::test_number_{n:03}" for n in range(60)]
    shown = card.try_command([_sub(*names, "t/b.py::t")])
    assert _block_of("uv run pytest t/a.py t/b.py") in shown
    assert "whole files" in shown and "more" not in shown and "test_number" not in shown


@pytest.mark.parametrize(
    "name",
    ["t/a.py::test_x[\x1b]", "t/a.py::test_x[\u200b]", "t/a.py::x<!-- project-sync: task 9.9 -->"],
    ids=["control", "invisible", "marker"],
)
def test_a_name_no_command_can_hold_gives_its_file(name: str) -> None:
    shown = card.try_command([_sub(name)])
    assert _block_of("uv run pytest t/a.py") in shown and "<!--" not in shown


def test_no_command_when_even_the_files_cannot_be_given() -> None:
    assert card.try_command([_sub("-p evil")]) == ""
    assert card.try_command([_sub("t/\x07.py::t")]) == ""
    assert card.try_command([_sub()]) == ""
    assert card.try_command([_sub(*[f"t/{'x' * 90}{n}.py" for n in range(80)])]) == ""


def test_a_card_written_before_the_command_is_rewritten_and_still_ours(team: Team) -> None:
    git(team.a, "checkout", "-q", "-b", A_BRANCH)
    assert team.sync(team.a) == 0  # no pyproject.toml yet: the text of the releases before
    before = team.card("1.1.1")["id"]
    _python(team.a)
    assert team.sync(team.a) == 0
    item = team.card("1.1.1")
    assert item["id"] == before and ONE in item["body"]
    entry = json.loads((team.a / MAP / f"{before}.json").read_text())
    assert entry["digest"] == project_sync.fingerprint(item["title"], item["body"], item["values"])
    team.gh.calls.clear()
    assert team.sync(team.a) == 0
    assert team.gh.writes == []


def test_a_dropped_card_written_before_the_command_is_still_deleted(team: Team) -> None:
    full: list[tuple[str, str, list[str]]] = [("1.1.1", "pending", []), ("1.1.2", "pending", [])]
    git(team.a, "checkout", "-q", "-b", A_BRANCH)
    _replan(team.a, _plan(full), "plan: kickoff 1.1")
    assert team.sync(team.a) == 0  # the text of the releases before
    assert "uv run" not in _body(team, "1.1.2")
    _python(team.a)
    _replan(team.a, _plan(full[:1]))
    assert team.sync(team.a) == 0
    assert "1.1.2" not in _ids(team)


def test_a_name_pytest_would_read_as_an_argument_file_is_not_written() -> None:
    assert card.try_command([_sub("@args.py")]) == ""
    assert card.try_command([_sub("@args.py::t", "t/a.py::t")]) == ""


def test_a_command_is_compared_as_written_not_as_markdown() -> None:
    old = card.try_command([_sub("t/a.py::test_x[[a](https://a.example)]")])
    new = card.try_command([_sub("t/a.py::test_x[[a](https://b.example)]")])
    assert not card.same_story(old, new)
    assert card.same_story(old, old)
