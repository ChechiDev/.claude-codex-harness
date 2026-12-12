"""`make project-sync`: the built-in Assignees field of the task items.

A task's draft gets the author of its PR; with no PR yet and the task under way, the
login running the sync (gh's). An assignee already there is never changed, phases and
non-draft items are never touched, and a failure only warns. Everything runs against
an in-memory GitHub behind the injected runner: nothing here reaches the network.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import project_sync
import pytest
from test_project_sync import BASIC, PROJECT_TOML, FakeGitHub, TaskSpec, _moving, _write_plan

BRANCH = "feat/1.1-parser"
DONE: dict[str, tuple[str, list[TaskSpec]]] = {
    "01": ("Foundations", [("1.1", "Parser", [("1.1.1", "done", []), ("1.1.2", "done", [])])])
}
ANA = {"id": "U_ana", "login": "ana", "is_bot": False, "name": "Ana"}


@dataclass
class AssigneeGitHub(FakeGitHub):
    """The fake Project plus the drafts' assignees, the viewer and the users."""

    viewer: str | None = "octocat"
    users: dict[str, str] = field(default_factory=lambda: {"octocat": "U_me", "ana": "U_ana"})
    dropped: set[str] = field(default_factory=set)  # GitHub answers, assigns nobody
    fail_assign: bool = False
    fail_pr_list: bool = False
    race: str | None = None  # a login assigned by hand between the read and the write
    odd_count: bool = False  # the re-read answers `false` for the assignee count

    @property
    def writes(self) -> list[list[str]]:
        return [*super().writes, *self.assigns]

    @property
    def targets(self) -> list[list[str]]:
        return [c for c in self.calls if any("user(login:" in a for a in c)]

    @property
    def assigns(self) -> list[list[str]]:
        graphql = [c for c in self.calls if c[1:3] == ["api", "graphql"]]
        return [c for c in graphql if _is(c, "mutation") and not _moving(c)]

    def assignees(self, plan_id: str) -> list[str]:
        return list(self.one(plan_id).get("assignees", []))

    def __call__(self, argv: Sequence[str], timeout: float) -> project_sync.Result:
        if self.fail_pr_list and list(argv[1:3]) == ["pr", "list"]:
            self.calls.append(list(argv))
            return project_sync.Result(1, "", "HTTP 502: server error")
        return super().__call__(argv, timeout)

    def _graphql(self, args: list[str]) -> project_sync.Result:
        flags = zip(args[::2], args[1::2], strict=True)
        pairs = {v.partition("=")[0]: (f, v.partition("=")[2]) for f, v in flags}
        assert all(flag in ("-f", "-F") for flag, _ in pairs.values())
        query = pairs["query"][1]
        if "updateProjectV2ItemPosition" in query:  # a position write: the base fake's
            return super()._graphql(args)
        if query.lstrip().startswith("mutation"):
            return self._assign(pairs["draft"][1], pairs["assignee"][1])
        if "user(login:" in query:
            return self._target(pairs["login"][1], pairs["item"][1])
        res = super()._graphql(args)
        answer = json.loads(res.stdout)
        if self.viewer is not None and answer.get("data"):
            answer["data"]["viewer"] = {"login": self.viewer}
        return project_sync.Result(res.returncode, json.dumps(answer), res.stderr)

    def _target(self, login: str, item_id: str) -> project_sync.Result:
        """The user's id and the item's draft, read again right before the write."""
        item = self.items[item_id]
        if self.race is not None:  # someone assigns it in the web meanwhile
            item["assignees"] = [self.race]
        uid = self.users.get(login)
        content = self._node(item)["content"]
        if self.odd_count:
            content["assignees"]["totalCount"] = False
        answer = {"data": {"user": {"id": uid} if uid else None, "node": {"content": content}}}
        return project_sync.Result(0, json.dumps(answer), "")

    def _assign(self, draft: str, uid: str) -> project_sync.Result:
        if self.fail_assign:
            return project_sync.Result(1, "", "GraphQL: Could not resolve to a node (assigneeIds)")
        item = next(i for i in self.items.values() if i["content_id"] == draft)
        login = next(name for name, ident in self.users.items() if ident == uid)
        if login not in self.dropped:
            item["assignees"] = [login]
        nodes = [{"login": name} for name in item.get("assignees", [])]
        draft_issue = {"id": draft, "assignees": {"nodes": nodes}}
        answer = {"data": {"updateProjectV2DraftIssue": {"draftIssue": draft_issue}}}
        return project_sync.Result(0, json.dumps(answer), "")

    def _node(self, item: dict[str, Any]) -> dict[str, Any]:
        node = super()._node(item)
        if item.get("issue"):  # a real issue or PR added by hand: not a draft
            node["content"] = {"__typename": "Issue"}
            return node
        node["content"]["assignees"] = {"totalCount": len(item.get("assignees", []))}
        return node


def _is(call: list[str], word: str) -> bool:
    return any(a.startswith("query=") and a[6:].lstrip().startswith(word) for a in call)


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


def _pr(author: object = ANA) -> dict[str, Any]:
    return {"number": 12, "headRefName": BRANCH, "state": "OPEN", "author": author}


def test_task_in_progress_without_pr_gets_the_runner(project: Path) -> None:
    gh = AssigneeGitHub()
    assert _run(gh) == 0  # a draft just created gets it in the same run
    assert gh.assignees("1.1") == ["octocat"]  # in progress, no PR: who runs the sync
    assert gh.assignees("1.2") == []  # Planned: nobody
    assert gh.assignees("01") == [] and gh.assignees("02") == []  # phases: never
    # its subtasks' rows by the same rule: 1.1.2 in progress; 1.1.1 done, 1.2.1 Planned
    assert gh.assignees("1.1.2") == ["octocat"]
    assert gh.assignees("1.1.1") == [] and gh.assignees("1.2.1") == []
    target, _ = gh.targets
    assert target[:3] == ["gh", "api", "graphql"]
    assert "login=octocat" in target and f"item={gh.one('1.1')['id']}" in target
    call, _ = gh.assigns
    assert call[:3] == ["gh", "api", "graphql"]
    assert f"draft={gh.one('1.1')['content_id']}" in call and "assignee=U_me" in call
    gh.calls.clear()
    assert _run(gh) == 0  # idempotent: already assigned, no write (and no extra read)
    assert gh.writes == [] and gh.targets == []


def test_an_existing_draft_gets_it_once_the_task_starts(project: Path) -> None:
    _write_plan(project, {"01": ("Foundations", [("1.1", "Parser", [("1.1.1", "pending", [])])])})
    gh = AssigneeGitHub()
    assert _run(gh) == 0
    assert gh.assignees("1.1") == [] and gh.targets == []  # Planned: nobody
    _write_plan(project, BASIC)
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.assignees("1.1") == ["octocat"]


def test_pr_author_is_the_assignee(project: Path) -> None:
    gh = AssigneeGitHub(prs=[_pr()])
    assert _run(gh) == 0
    assert gh.assignees("1.1") == ["ana"]
    assert any(c[1:3] == ["pr", "list"] and "author" in c[-1] for c in gh.calls)


def test_a_managed_user_login_is_a_person(project: Path) -> None:
    emu = {"id": "U_emu", "login": "mona-cat_octo", "is_bot": False}
    gh = AssigneeGitHub(prs=[_pr(emu)])
    gh.users["mona-cat_octo"] = "U_emu"
    assert _run(gh) == 0
    assert gh.assignees("1.1") == ["mona-cat_octo"]


@pytest.mark.parametrize(
    "author",
    [
        {"id": "BOT_1", "login": "app/dependabot", "is_bot": True},
        {"id": "BOT_2", "login": "renovate", "is_bot": True},
        {"id": "U_x", "login": "ci[bot]", "is_bot": False},
        {"id": "U_x", "login": "--web", "is_bot": False},
        {"id": "U_x", "login": "a" * 40, "is_bot": False},
        {"id": "U_x", "login": "mona_", "is_bot": False},
        {"id": "U_x", "login": "a b", "is_bot": False},
        {"id": "U_x", "login": 7, "is_bot": False},
        {"id": "U_x", "login": "ana"},  # is_bot missing: not known to be a person
        {"login": ""},
        None,
        "ana",
    ],
)
def test_bot_or_unreadable_author_leaves_it_empty(project: Path, author: object) -> None:
    gh = AssigneeGitHub(prs=[_pr(author)])
    assert _run(gh) == 0
    assert gh.assignees("1.1") == []  # a PR whose author is no person: nobody, not the runner
    assert gh.assigns == [] and gh.targets == []


def test_an_existing_assignee_is_never_changed(project: Path) -> None:
    gh = AssigneeGitHub(viewer=None)
    assert _run(gh) == 0
    gh.one("1.1")["assignees"] = ["bob"]
    gh.prs, gh.calls = [_pr()], []
    assert _run(gh) == 0
    assert gh.assignees("1.1") == ["bob"]
    task = f"item={gh.one('1.1')['id']}"
    assert not [c for c in gh.targets if task in c]  # the task: only the PR field changed
    assert gh.assignees("1.1.1") == ["ana"] == gh.assignees("1.1.2")  # its empty subtasks


def test_an_assignee_set_since_the_read_stays(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = AssigneeGitHub(race="bob")
    assert _run(gh) == 0
    assert gh.assignees("1.1") == ["bob"] == gh.assignees("1.1.2")
    assert len(gh.targets) == 2 and gh.assigns == []  # the task and its subtask 1.1.2
    assert "assign 1.1" not in capsys.readouterr().out


def test_finished_task_without_pr_stays_empty(project: Path) -> None:
    _write_plan(project, DONE)
    (project / "progress/task_close_1.1.md").write_text("# R\n\n**Verdict:** TASK_CLOSE_APPROVED\n")
    gh = AssigneeGitHub()
    assert _run(gh) == 0
    assert gh.one("1.1")["values"]["Status"] == "Closed"
    assert gh.assignees("1.1") == []
    assert gh.assigns == []


def test_task_in_review_without_pr_gets_the_runner(project: Path) -> None:
    _write_plan(project, DONE)
    gh = AssigneeGitHub()
    assert _run(gh) == 0
    assert gh.one("1.1")["values"]["Status"] == "In review"
    assert gh.assignees("1.1") == ["octocat"]


def test_a_non_draft_item_is_not_touched(project: Path) -> None:
    gh = AssigneeGitHub(viewer=None)
    assert _run(gh) == 0
    gh.one("1.1")["issue"] = True
    gh.viewer, gh.calls = "octocat", []
    assert _run(gh) == 0
    task = f"item={gh.one('1.1')['id']}"
    assert not [c for c in gh.targets if task in c]
    (call,) = gh.assigns  # only its subtask 1.1.2, a draft
    assert f"draft={gh.one('1.1.2')['content_id']}" in call


@pytest.mark.parametrize("viewer", [None, "ci-bot[bot]", "-x"])
def test_no_readable_runner_no_assignee(project: Path, viewer: str | None) -> None:
    gh = AssigneeGitHub(viewer=viewer)
    assert _run(gh) == 0
    assert gh.assignees("1.1") == []
    assert gh.assigns == [] and gh.targets == []


def test_unknown_prs_do_not_assign_the_runner(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = AssigneeGitHub(fail_pr_list=True)  # a PR may exist: the runner is no safe guess
    assert _run(gh) == 0
    assert gh.assigns == [] and gh.targets == []
    assert "PR field is left as it is" in capsys.readouterr().err


@pytest.mark.parametrize("how", ["dropped", "error", "no user", "odd count"])
def test_a_failed_assignment_warns_and_the_sync_goes_on(
    project: Path, capsys: pytest.CaptureFixture[str], how: str
) -> None:
    gh = AssigneeGitHub(prs=[_pr()], fail_assign=how == "error")
    gh.dropped = {"ana"} if how == "dropped" else set()
    if how == "no user":
        gh.users.pop("ana")
    gh.odd_count = how == "odd count"
    assert _run(gh) == 0
    out = capsys.readouterr()
    assert "WARN" in out.err and "1.1 not assigned to ana" in out.err
    assert "assign 1.1" not in out.out  # not counted as a change written
    assert gh.assignees("1.1") == []
    assert gh.one("1.2") and gh.one("02")  # the rest of the sync went on


def test_a_failed_assignment_in_a_gate_is_a_warn_not_a_failure(project: Path) -> None:
    gh = AssigneeGitHub(fail_assign=True)
    assert _run(gh, "--gate", "--budget", "60") == 0
    assert gh.one("1.2")


def test_dry_run_lists_the_assignments(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    gh = AssigneeGitHub()
    assert _run(gh, "--dry-run") == 0  # new items too
    assert gh.writes == [] and gh.targets == []
    out = capsys.readouterr().out
    assert "would assign 1.1 to octocat" in out
    assert "would assign 1.1.2 to octocat" in out  # its subtask in progress
    assert "assign 1.2 to" not in out and "assign 1.2.1 to" not in out


def test_budget_used_up_stops_before_the_assignment(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = AssigneeGitHub()
    real = project_sync.GitHub.assign_draft

    def late(self: project_sync.GitHub, item: str, login: str) -> bool:
        self.deadline = 0.0  # the budget runs out right before this write
        return real(self, item, login)

    monkeypatch.setattr(project_sync.GitHub, "assign_draft", late)
    assert _run(gh, "--gate", "--budget", "60") == project_sync.GATE_WARNED
    assert gh.assigns == [] and gh.targets == []
    assert "time budget used up" in capsys.readouterr().err
