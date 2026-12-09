"""`make project-init`: create and configure the GitHub Project the plan is mirrored into.

Every test drives an in-memory fake of `gh` through the injected runner (and fake
answers through the injected prompt): nothing here ever reaches the network.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import _config
import project_init
import project_sync
import pytest
from conftest import TOOLKIT

WANTED = [
    ("Planned", "GRAY"),
    ("In progress", "BLUE"),
    ("In review", "YELLOW"),
    ("Done", "GREEN"),
    ("Closed", "PURPLE"),
    ("Superseded", "RED"),
]
DEFAULT_STATUS = [("Todo", "GREEN"), ("In Progress", "YELLOW"), ("Done", "PURPLE")]
RE_OPTION = re.compile(r'\{name: "([^"]*)", color: ([A-Z]+), description: "[^"]*"\}')


def _opt(args: Sequence[str], name: str) -> str | None:
    found = [a.split("=", 1)[1] for a in args if a.startswith(f"--{name}=")]
    return found[-1] if found else None


@dataclass
class FakeGh:
    """gh as project_init sees it: the user, their scopes, the Projects of each owner."""

    login: str = "octocat"
    scopes: str | None = "gist, project, read:org, repo"
    status: list[tuple[str, str]] | None = field(default_factory=lambda: list(DEFAULT_STATUS))
    items: int = 0
    next_number: int = 3
    fail_update: bool = False
    fail_create: str = ""
    projects: dict[tuple[str, int], dict[str, Any]] = field(default_factory=dict)
    calls: list[list[str]] = field(default_factory=list)
    timeouts: list[float] = field(default_factory=list)

    def add(self, owner: str, number: int, title: str = "Existing") -> dict[str, Any]:
        options = None if self.status is None else [list(o) for o in self.status]
        project = {"title": title, "status": options, "items": self.items}
        self.projects[(owner.casefold(), number)] = project
        return project

    @property
    def creates(self) -> list[list[str]]:
        return [c for c in self.calls if c[1:3] == ["project", "create"]]

    @property
    def mutations(self) -> list[str]:
        out = []
        for call in self.calls:
            query = next((a[6:] for a in call if a.startswith("query=")), "")
            if query.lstrip().startswith("mutation"):
                out.append(query)
        return out

    def __call__(self, argv: Sequence[str], timeout: float) -> project_sync.Result:
        args = list(argv)
        assert all(isinstance(a, str) for a in args)
        self.calls.append(args)
        self.timeouts.append(timeout)
        if args[1:] == ["api", "--include", "user"]:
            return self._user()
        if args[1:3] == ["project", "create"]:
            return self._create(args[3:])
        if args[1:3] == ["api", "graphql"]:
            return self._graphql(args[3:])
        return project_sync.Result(1, "", f"fake gh: unknown command {args[1:3]}")

    def _user(self) -> project_sync.Result:
        head = ["HTTP/2.0 200 OK", "Content-Type: application/json; charset=utf-8"]
        if self.scopes is not None:
            head.append(f"X-Oauth-Scopes: {self.scopes}")
        body = json.dumps({"login": self.login, "id": 1})
        return project_sync.Result(0, "\r\n".join([*head, "", body]), "")

    def _create(self, args: list[str]) -> project_sync.Result:
        if self.fail_create:
            return project_sync.Result(1, "", self.fail_create)
        owner, title = _opt(args, "owner"), _opt(args, "title")
        assert owner and title is not None and "--format=json" in args
        number = self.next_number
        self.next_number += 1
        self.add(owner, number, title)
        url = f"https://github.com/users/{owner}/projects/{number}"
        return project_sync.Result(0, json.dumps({"number": number, "url": url}), "")

    def _graphql(self, args: list[str]) -> project_sync.Result:
        pairs = {}
        for flag, value in zip(args[::2], args[1::2], strict=True):
            key, _, val = value.partition("=")
            pairs[key] = (flag, val)
        query = pairs["query"][1]
        if query.lstrip().startswith("mutation"):
            return self._mutation(query, pairs)
        owner, number = pairs["owner"][1], int(pairs["number"][1])
        assert pairs["number"][0] == "-F"
        project = self.projects.get((owner.casefold(), number))
        if project is None:
            data: dict[str, Any] = {"repositoryOwner": {"projectV2": None}}
            return project_sync.Result(0, json.dumps({"data": data}), "")
        status = project["status"]
        node = None
        if status is not None:
            node = {
                "__typename": "ProjectV2SingleSelectField",
                "id": f"F_{owner}_{number}",
                "name": "Status",
                "options": [
                    {"id": f"O{i}", "name": n, "color": c} for i, (n, c) in enumerate(status)
                ],
            }
        answer = {
            "id": f"PVT_{owner}_{number}",
            "title": project["title"],
            "items": {"totalCount": project["items"]},
            "field": node,
        }
        data = {"repositoryOwner": {"projectV2": answer}}
        return project_sync.Result(0, json.dumps({"data": data}), "")

    def _mutation(self, query: str, pairs: dict[str, tuple[str, str]]) -> project_sync.Result:
        if self.fail_update:
            return project_sync.Result(1, "", "gh: GraphQL: not allowed (ghp_abcdefghijklmnop)")
        options = [list(o) for o in RE_OPTION.findall(query)]
        if "updateProjectV2Field" in query:
            fid = pairs["field"][1]
            target = next(p for (o, n), p in self.projects.items() if fid == f"F_{o}_{n}")
        else:
            assert "createProjectV2Field" in query and 'name: "Status"' in query
            pid = pairs["project"][1]
            target = next(p for (o, n), p in self.projects.items() if pid == f"PVT_{o}_{n}")
        target["status"] = options
        return project_sync.Result(0, json.dumps({"data": {}}), "")


class Answers:
    """The human at the prompts: answers in order; records every question."""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.asked: list[str] = []

    def __call__(self, question: str) -> str:
        self.asked.append(question)
        if not self.answers:
            raise AssertionError(f"unexpected question: {question}")
        return self.answers.pop(0)


NO_QUESTIONS = Answers()
PREVIOUS = (
    '# my project\n[git]\nbranch = "feat/{task}-{slug}"  # keep me\n\n'
    '[[areas]]\nname = "Core"\npaths = ["src/**"]\n'
)


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "widgets"
    path.mkdir()
    (path / "harness.toml").write_text(PREVIOUS)
    monkeypatch.chdir(path)
    return path


def _run(gh: FakeGh, *args: str, answers: Answers = NO_QUESTIONS, tty: bool = True) -> int:
    return project_init.main(list(args), runner=gh, prompt=answers, interactive=tty)


def _status(gh: FakeGh, owner: str, number: int) -> list[tuple[str, str]]:
    return [(o[0], o[1]) for o in gh.projects[(owner, number)]["status"]]


# ── the happy paths ──────────────────────────────────────────────────────────


def test_interactive_defaults_create_and_configure(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGh()
    answers = Answers("", "", "")
    assert _run(gh, answers=answers) == 0
    assert answers.asked[0] == "GitHub owner (user or org) [octocat]: "
    assert answers.asked[1] == "Project title [widgets]: "
    assert answers.asked[2].endswith("[Y/n]: ")
    assert "harness.toml" in answers.asked[2]
    [create] = gh.creates
    assert _opt(create, "owner") == "octocat" and _opt(create, "title") == "widgets"
    assert _status(gh, "octocat", 3) == WANTED
    text = (root / "harness.toml").read_text()
    assert text.startswith(PREVIOUS)  # the previous content is intact
    assert text.endswith('[project]\nowner = "octocat"\nnumber = 3\n')
    assert _config.load_project(root) == _config.ProjectConfig("octocat", 3)
    assert _config.load(root).areas  # the rest still parses
    out = capsys.readouterr().out
    assert "make project-sync" in out


def test_flags_ask_nothing(root: Path) -> None:
    gh = FakeGh()
    assert _run(gh, "--yes", "--owner=acme", "--title=Road map", tty=False) == 0
    [create] = gh.creates
    assert _opt(create, "owner") == "acme" and _opt(create, "title") == "Road map"
    assert _config.load_project(root) == _config.ProjectConfig("acme", 3)
    assert _status(gh, "acme", 3) == WANTED


def test_yes_alone_uses_login_and_repo_name(root: Path) -> None:
    gh = FakeGh()
    assert _run(gh, "--yes", tty=False) == 0
    [create] = gh.creates
    assert _opt(create, "owner") == "octocat" and _opt(create, "title") == "widgets"


def test_typed_answers_override_the_defaults(root: Path) -> None:
    gh = FakeGh()
    assert _run(gh, answers=Answers("acme", "Plan board", "y")) == 0
    [create] = gh.creates
    assert _opt(create, "owner") == "acme" and _opt(create, "title") == "Plan board"


def test_missing_harness_toml_is_created(root: Path) -> None:
    (root / "harness.toml").unlink()
    gh = FakeGh()
    assert _run(gh, "--yes") == 0
    assert (root / "harness.toml").read_text() == '[project]\nowner = "octocat"\nnumber = 3\n'


def test_file_without_trailing_newline_stays_valid(root: Path) -> None:
    (root / "harness.toml").write_text('[pr]\ngh = "gh"')
    assert _run(FakeGh(), "--yes") == 0
    text = (root / "harness.toml").read_text()
    assert text.startswith('[pr]\ngh = "gh"\n')
    assert _config.load_project(root) == _config.ProjectConfig("octocat", 3)


def test_missing_status_field_is_created(root: Path) -> None:
    gh = FakeGh(status=None)
    assert _run(gh, "--yes") == 0
    [mutation] = gh.mutations
    assert "createProjectV2Field" in mutation
    assert _status(gh, "octocat", 3) == WANTED


def test_every_call_is_an_argument_list_with_the_timeout(root: Path) -> None:
    gh = FakeGh()
    assert _run(gh, "--yes", "--timeout=12") == 0
    assert gh.timeouts and set(gh.timeouts) == {12.0}
    assert all(c[0] == "gh" for c in gh.calls)


def test_configured_gh_binary_is_used(root: Path) -> None:
    (root / "harness.toml").write_text('[pr]\ngh = "/opt/gh"\n')
    gh = FakeGh()
    assert _run(gh, "--yes") == 0
    assert {c[0] for c in gh.calls} == {"/opt/gh"}


# ── what stops it before anything is created ─────────────────────────────────


def test_missing_project_scope_fails_and_touches_nothing(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGh(scopes="gist, read:org, repo, read:project")
    assert _run(gh, "--yes") == 1
    err = capsys.readouterr().err
    assert "[FAIL]" in err and "gh auth refresh -s project" in err
    assert not gh.creates and not gh.mutations
    assert (root / "harness.toml").read_text() == PREVIOUS


def test_unknown_scopes_warn_and_go_on(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    gh = FakeGh(scopes=None)  # a fine-grained token: no X-OAuth-Scopes header
    assert _run(gh, "--yes") == 0
    assert "[WARN]" in capsys.readouterr().err
    assert len(gh.creates) == 1


def test_existing_project_section_creates_nothing(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = PREVIOUS + '\n[project]\nowner = "acme"\nnumber = 7\n'
    (root / "harness.toml").write_text(before)
    gh = FakeGh()
    assert _run(gh) == 0  # no question either
    assert "acme/7" in capsys.readouterr().out
    assert not gh.creates and not gh.mutations
    assert (root / "harness.toml").read_text() == before


def test_without_tty_and_without_yes_fails_without_calling_gh(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGh()
    assert _run(gh, "--owner=acme", "--title=x", tty=False) == 2
    assert "--yes" in capsys.readouterr().err
    assert gh.calls == []


def test_saying_no_creates_nothing(root: Path) -> None:
    gh = FakeGh()
    assert _run(gh, answers=Answers("", "", "n")) == 0
    assert not gh.creates and (root / "harness.toml").read_text() == PREVIOUS


def test_end_of_input_at_a_prompt_cancels(root: Path) -> None:
    def closed(_: str) -> str:
        raise EOFError

    gh = FakeGh()
    assert project_init.main([], runner=gh, prompt=closed, interactive=True) == 1
    assert not gh.creates


@pytest.mark.parametrize(
    "owner", ["-rf", "acme corp", "acme;rm", "a" * 40, "acme\nx", "", "acme/x", "ácme"]
)
def test_hostile_owner_is_refused(root: Path, owner: str) -> None:
    gh = FakeGh()
    assert _run(gh, "--yes", f"--owner={owner}") == 2
    assert not gh.creates


def test_hostile_owner_typed_at_the_prompt_is_refused(root: Path) -> None:
    gh = FakeGh()
    assert _run(gh, answers=Answers("bad owner", "", "")) == 2
    assert not gh.creates


@pytest.mark.parametrize("title", ["two\nlines", "tab\there", "nul\0", "  ", "x" * 257, " "])
def test_hostile_title_is_refused(root: Path, title: str) -> None:
    gh = FakeGh()
    assert _run(gh, "--yes", f"--title={title}") == 2
    assert not gh.creates


def test_title_that_looks_like_a_flag_stays_a_value(root: Path) -> None:
    gh = FakeGh()
    assert _run(gh, "--yes", "--title=--help") == 0
    [create] = gh.creates
    assert "--title=--help" in create and "--help" not in create


def test_symlinked_harness_toml_is_refused_before_creating(root: Path, tmp_path: Path) -> None:
    real = tmp_path / "elsewhere.toml"
    real.write_text("")
    (root / "harness.toml").unlink()
    (root / "harness.toml").symlink_to(real)
    gh = FakeGh()
    assert _run(gh, "--yes") == 1
    assert not gh.creates and real.read_text() == ""


def test_invalid_harness_toml_fails_before_creating(root: Path) -> None:
    (root / "harness.toml").write_text("[git\n")
    gh = FakeGh()
    assert _run(gh, "--yes") == 1
    assert not gh.creates


# ── failure half way, and the resume with --number ───────────────────────────


def test_failure_after_create_leaves_harness_toml_alone_and_says_how_to_resume(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGh(fail_update=True)
    assert _run(gh, "--yes", "--owner=acme") == 1
    err = capsys.readouterr().err
    assert "--owner=acme --number=3" in err and "make project-init" in err
    assert "ghp_abcdefghijklmnop" not in err and "[redacted]" in err
    assert "by hand" in err and "Planned (gray)" in err
    assert (root / "harness.toml").read_text() == PREVIOUS
    # the re-run configures Project 3 instead of creating another one
    gh.fail_update = False
    assert _run(gh, "--yes", "--owner=acme", "--number=3") == 0
    assert len(gh.creates) == 1
    assert _status(gh, "acme", 3) == WANTED
    assert _config.load_project(root) == _config.ProjectConfig("acme", 3)


def test_number_of_a_ready_project_changes_nothing_in_it(root: Path) -> None:
    gh = FakeGh(status=list(WANTED))
    gh.add("acme", 9)
    assert _run(gh, "--yes", "--owner=acme", "--number=9") == 0
    assert not gh.creates and not gh.mutations
    assert _config.load_project(root) == _config.ProjectConfig("acme", 9)


def test_number_asks_no_title(root: Path) -> None:
    gh = FakeGh()
    gh.add("octocat", 9)
    answers = Answers("", "")
    assert _run(gh, "--number=9", answers=answers) == 0
    assert not any("title" in q for q in answers.asked)


def test_number_not_found_fails(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    gh = FakeGh()
    assert _run(gh, "--yes", "--owner=acme", "--number=42") == 1
    assert "acme/42" in capsys.readouterr().err
    assert (root / "harness.toml").read_text() == PREVIOUS


@pytest.mark.parametrize("number", ["0", "-1", "x"])
def test_bad_number_is_usage(root: Path, number: str) -> None:
    gh = FakeGh()
    with pytest.raises(SystemExit) as exc:
        _run(gh, "--yes", f"--number={number}")
    assert exc.value.code == 2
    assert gh.calls == []


def test_status_with_items_is_not_replaced(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    gh = FakeGh(items=4)
    gh.add("acme", 9)
    assert _run(gh, "--yes", "--owner=acme", "--number=9") == 1
    assert "item" in capsys.readouterr().err
    assert not gh.mutations
    assert (root / "harness.toml").read_text() == PREVIOUS


def test_status_with_items_and_every_option_is_kept(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGh(items=4, status=[(n.upper(), "GRAY") for n, _ in WANTED])
    gh.add("acme", 9)
    assert _run(gh, "--yes", "--owner=acme", "--number=9") == 0
    assert "[WARN]" in capsys.readouterr().err
    assert not gh.mutations
    assert _config.load_project(root) == _config.ProjectConfig("acme", 9)


def test_unknown_item_count_never_replaces_status(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = FakeGh()
    gh.add("acme", 9)["items"] = None
    assert _run(gh, "--yes", "--owner=acme", "--number=9") == 1
    assert not gh.mutations
    assert (root / "harness.toml").read_text() == PREVIOUS


def test_crlf_file_is_kept_byte_for_byte(root: Path) -> None:
    before = b'[pr]\r\ngh = "gh"\r\n'
    (root / "harness.toml").write_bytes(before)
    assert _run(FakeGh(), "--yes") == 0
    after = (root / "harness.toml").read_bytes()
    assert after == before + b'\r\n[project]\r\nowner = "octocat"\r\nnumber = 3\r\n'
    assert _config.load_project(root) == _config.ProjectConfig("octocat", 3)


def test_hostile_status_names_read_back_are_sanitized(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGh(status=[("\x1b[31m ghp_abcdefghijklmnop", "RED")])

    def ignore(query: str, pairs: dict[str, tuple[str, str]]) -> project_sync.Result:
        return project_sync.Result(0, "{}", "")

    monkeypatch.setattr(gh, "_mutation", ignore)
    assert _run(gh, "--yes") == 1
    err = capsys.readouterr().err
    assert "\x1b" not in err
    assert "ghp_abcdefghijklmnop" not in err


def test_status_that_does_not_take_the_options_fails(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGh()
    monkeypatch.setattr(gh, "_mutation", lambda q, p: project_sync.Result(0, "{}", ""))
    assert _run(gh, "--yes") == 1
    err = capsys.readouterr().err
    assert "--number=3" in err
    assert (root / "harness.toml").read_text() == PREVIOUS


def test_create_failure_writes_nothing(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    gh = FakeGh(fail_create="HTTP 403 token ghp_abcdefghijklmnop")
    assert _run(gh, "--yes") == 1
    err = capsys.readouterr().err
    assert "[redacted]" in err and "ghp_abcdefghijklmnop" not in err
    assert "--number=<its number>" in err  # it may exist anyway: adopt, never re-create
    assert (root / "harness.toml").read_text() == PREVIOUS


def test_a_section_written_meanwhile_is_not_duplicated(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gh = FakeGh()
    real = gh._create

    def racing(args: list[str]) -> project_sync.Result:
        with (root / "harness.toml").open("a") as handle:
            handle.write('[project]\nowner = "acme"\nnumber = 7\n')
        return real(args)

    monkeypatch.setattr(gh, "_create", racing)
    assert _run(gh, "--yes") == 1
    assert (root / "harness.toml").read_text().count("[project]") == 1


# ── pieces ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("url", "name"),
    [
        ("git@github.com:acme/widgets.git", "widgets"),
        ("https://github.com/acme/widgets", "widgets"),
        ("https://github.com/acme/widgets.git/", "widgets"),
        ("ssh://git@host:22/acme/widgets.git", "widgets"),
        ("", None),
    ],
)
def test_repo_name(url: str, name: str | None) -> None:
    assert project_init.repo_name(url) == name


def test_status_spec_matches_the_mirror() -> None:
    assert tuple(n for n, _, _ in project_init.STATUS_OPTIONS) == project_sync.STATUSES
    assert [(n, c) for n, c, _ in project_init.STATUS_OPTIONS] == WANTED


def test_write_is_atomic_and_keeps_the_mode(root: Path) -> None:
    path = root / "harness.toml"
    os.chmod(path, 0o640)
    project_init.write_project(root, "acme", 5)
    assert path.stat().st_mode & 0o777 == 0o640
    assert not [p for p in root.iterdir() if p.name != "harness.toml"]


def test_harness_mk_has_the_target() -> None:
    text = (TOOLKIT / "lib" / "harness.mk").read_text()
    assert "\nproject-init:\n\t@python3 -B harness/project_init.py $(PROJECT_INIT_FLAGS)\n" in text
    assert ".PHONY: project-init\n" in text
