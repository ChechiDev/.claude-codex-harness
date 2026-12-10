"""`make project-sync`: the Release and Changelog fields and one milestone per release.

Only an approved, sealed release plan (docs/releases.md, `applies: yes`) gives the
Release field and the milestones; without one the sync is what it was. The Changelog
field appears once the changelog is activated. Everything runs against an in-memory
GitHub behind the injected runner: nothing here reaches the network.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import _releases
import project_sync
import pytest
from test_project_sync import BASIC, PROJECT_TOML, FakeGitHub, _opt, _write_plan, _write_plan_sync

REPO = "repos/acme/app"
HOST = "--hostname=github.com"
WRITE_METHODS = ("--method=POST", "--method=PATCH")
ROWS = "| 0.1.0 | 01 | Parse the input |\n| 0.2.0 | 02 | Deliver the graph |\n"
T1, T2 = "0.1.0 — Parse the input", "0.2.0 — Deliver the graph"


@dataclass
class ReleaseGitHub(FakeGitHub):
    """The fake Project plus the repository's milestones and the PRs' milestone."""

    milestones: list[dict[str, Any]] = field(default_factory=list)
    broken_milestone_page: bool = False
    drop_assign: bool = False  # 200, milestone dropped (no push access)

    @property
    def writes(self) -> list[list[str]]:
        rest = [c for c in self.calls if c[1] == "api" and c[2] in WRITE_METHODS]
        return [*super().writes, *rest]

    @property
    def milestone_writes(self) -> list[list[str]]:
        return [c for c in self.writes if c[1] == "api"]

    @property
    def rest_calls(self) -> list[list[str]]:
        return [
            c
            for c in self.calls
            if c[1:2] == ["repo"] or c[1:3] == ["api", "--method=GET"] or c in self.milestone_writes
        ]

    def titled(self, title: str) -> dict[str, Any]:
        found = [m for m in self.milestones if m["title"] == title]
        assert len(found) == 1, (title, self.milestones)
        return found[0]

    def __call__(self, argv: Sequence[str], timeout: float) -> project_sync.Result:
        args = list(argv)
        if len(args) > 4 and args[1] == "api" and args[2].startswith("--method="):
            self.calls.append(args)
            self.timeouts.append(timeout)
            assert args[3] == HOST  # pinned to the repository's host
            return self._rest(args[2].split("=", 1)[1], args[4], args[5:])
        if args[1:3] == ["repo", "view"]:
            self.calls.append(args)
            assert args[3:] == ["--json=nameWithOwner,url"]
            repo = {"nameWithOwner": "acme/app", "url": "https://github.com/acme/app"}
            return project_sync.Result(0, json.dumps(repo), "")
        return super().__call__(argv, timeout)

    def _pr_list(self, args: list[str]) -> project_sync.Result:
        """gh's order (newest first) and its --limit."""
        state = _opt(args, "state")
        assert state in ("all", "open", "merged")
        assert "milestone" in (_opt(args, "json") or "").split(",")
        head = _opt(args, "head")
        prs = [{"isCrossRepository": False, **pr} for pr in self.prs]
        prs = [pr for pr in prs if head is None or pr["headRefName"] == head]
        prs = [pr for pr in prs if state == "all" or pr["state"].lower() == state]
        prs.sort(key=lambda pr: -pr["number"])
        return project_sync.Result(0, json.dumps(prs[: int(_opt(args, "limit") or 30)]), "")

    def _rest(self, method: str, endpoint: str, rest: list[str]) -> project_sync.Result:
        assert endpoint.startswith(REPO + "/"), endpoint  # gh fills in this repository
        url = urlsplit(endpoint)
        parts = url.path.split("/")[3:]
        body: dict[str, Any] = {}
        for arg in rest:
            flag, _, pair = arg.partition("=")
            key, _, value = pair.partition("=")
            assert flag in ("--raw-field", "--field"), arg
            body[key] = int(value) if flag == "--field" else value
        if method == "GET" and parts == ["milestones"]:
            return self._list(parse_qs(url.query))
        if method == "POST" and parts == ["milestones"]:
            if any(m["title"] == body["title"] for m in self.milestones):
                return project_sync.Result(1, "", "HTTP 422: Validation Failed (already_exists)")
            number = max((m["number"] for m in self.milestones), default=0) + 1
            new = {"number": number, "title": body["title"], "state": "open"}
            self.milestones.append(new)
            return project_sync.Result(0, json.dumps(new), "")
        if method == "PATCH" and parts[0] == "milestones":
            found = next(m for m in self.milestones if m["number"] == int(parts[1]))
            found.update(body)
            return project_sync.Result(0, json.dumps(found), "")
        if method == "PATCH" and parts[0] == "issues":
            pr = next(p for p in self.prs if p["number"] == int(parts[1]))
            ms = next(m for m in self.milestones if m["number"] == body["milestone"])
            if not self.drop_assign:
                pr["milestone"] = {"number": ms["number"], "title": ms["title"]}
            return project_sync.Result(0, json.dumps(pr), "")
        return project_sync.Result(1, "", f"fake gh api: unknown {method} {endpoint}")

    def _list(self, query: dict[str, list[str]]) -> project_sync.Result:
        assert query["state"] == ["all"] and query["per_page"] == ["100"]
        page = int(query["page"][0])
        if self.broken_milestone_page and page == 2:
            return project_sync.Result(0, '{"message": "oops"}', "")
        ordered = sorted(self.milestones, key=lambda m: m["number"])
        chunk = ordered[(page - 1) * 100 : page * 100]
        return project_sync.Result(0, json.dumps(chunk), "")


def _release_plan(
    root: Path, rows: str = ROWS, applies: str = "yes", verdict: str | None = "approved"
) -> None:
    """docs/releases.md with these rows; verdict approved/sealed, approved (unsealed),
    rejected, or None (not reviewed)."""
    (root / "docs" / "releases.md").write_text(
        f"# Releases\n- applies: {applies}\n- versioning: semver\n- version source: VERSION\n"
        "- audience: developers\n\n## Planned releases\n| release | phases | goal |\n"
        f"|---|---|---|\n{rows}\n## Why these releases\n- 0.1.0 (MVP): x\n\n"
        "## Compatibility\nsemver\n\n## Patches and early releases\nnone\n"
    )
    review = root / "progress" / "releases_review.md"
    token = {"approved": "RELEASES_APPROVED", "unsealed": "RELEASES_APPROVED"}.get(
        verdict or "", "CHANGES_REQUESTED"
    )
    if verdict is not None:
        review.write_text(f"# Review\n\n**Verdict:** {token}\n")
    if verdict == "approved":
        assert _releases.seal(root) == 0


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


def _pr(number: int, branch: str, state: str = "OPEN", milestone: Any = None) -> dict[str, Any]:
    return {"number": number, "headRefName": branch, "state": state, "milestone": milestone}


# ── no approved release plan: the sync is what it was ────────────────────────


def test_without_a_release_plan_nothing_new_appears(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = ReleaseGitHub()
    assert _run(gh) == 0
    names = [f["name"] for f in gh.fields]
    assert "Release" not in names and "Changelog" not in names
    assert gh.rest_calls == []
    out = capsys.readouterr()
    assert "release" not in (out.out + out.err).lower()


@pytest.mark.parametrize("verdict", [None, "rejected", "unsealed"])
def test_a_release_plan_not_approved_and_sealed_is_not_used(
    project: Path, capsys: pytest.CaptureFixture[str], verdict: str | None
) -> None:
    _release_plan(project, verdict=verdict)
    gh = ReleaseGitHub()
    assert _run(gh) == 0
    assert "Release" not in [f["name"] for f in gh.fields]
    assert gh.rest_calls == []
    out = capsys.readouterr()
    assert "docs/releases.md" in out.out + out.err


def test_applies_no_gives_no_release_field_nor_milestones(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _release_plan(project, rows="", applies="no: an internal tool")
    gh = ReleaseGitHub()
    assert _run(gh) == 0
    assert "Release" not in [f["name"] for f in gh.fields]
    assert gh.rest_calls == []
    assert "do not apply" in capsys.readouterr().out


def test_a_plan_changed_after_its_seal_warns_and_leaves_everything(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _release_plan(project)
    gh = ReleaseGitHub()
    assert _run(gh) == 0
    assert gh.titled(T1)
    doc = project / "docs" / "releases.md"
    doc.write_text(doc.read_text().replace("Parse the input", "Parse every input"))
    gh.calls.clear()
    capsys.readouterr()
    assert _run(gh) == 0
    assert gh.writes == [] and gh.rest_calls == []
    assert gh.one("01")["values"]["Release"] == "0.1.0"  # left as it is
    assert "WARN" in capsys.readouterr().err


# ── the Release field and the milestones ─────────────────────────────────────


def test_release_field_and_one_milestone_per_release(project: Path) -> None:
    _release_plan(project)
    gh = ReleaseGitHub()
    assert _run(gh) == 0
    assert gh.field_named("Release")["dataType"] == "TEXT"
    assert gh.one("01")["values"]["Release"] == "0.1.0"
    assert gh.one("1.1")["values"]["Release"] == "0.1.0"
    assert gh.one("1.2")["values"]["Release"] == "0.1.0"
    assert gh.one("02")["values"]["Release"] == "0.2.0"
    assert [(m["title"], m["state"]) for m in gh.milestones] == [(T1, "open"), (T2, "open")]


def test_second_run_writes_nothing(project: Path) -> None:
    _release_plan(project)
    gh = ReleaseGitHub(prs=[_pr(12, "feat/1.1-parser")])
    assert _run(gh) == 0
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.writes == []


def test_the_milestone_title_is_one_argument_never_a_flag(project: Path) -> None:
    _release_plan(project, rows="| 0.1.0 | 01, 02 | --web @someone |\n")
    gh = ReleaseGitHub()
    assert _run(gh) == 0
    create = next(c for c in gh.milestone_writes if c[2] == "--method=POST")
    assert create[3:] == [HOST, f"{REPO}/milestones", "--raw-field=title=0.1.0 — --web @someone"]
    assert gh.titled("0.1.0 — --web @someone")


def test_an_existing_milestone_with_the_title_is_adopted_even_closed(project: Path) -> None:
    _release_plan(project)
    gh = ReleaseGitHub(
        milestones=[{"number": 5, "title": T1, "state": "closed"}],
        prs=[_pr(12, "feat/1.1-parser")],
    )
    assert _run(gh) == 0
    assert gh.titled(T1) == {"number": 5, "title": T1, "state": "closed"}  # never reopened
    assert len(gh.milestones) == 2
    assert gh.prs[0]["milestone"]["number"] == 5


def test_a_changed_goal_renames_its_milestone(project: Path) -> None:
    _release_plan(project)
    gh = ReleaseGitHub()
    assert _run(gh) == 0
    number = gh.titled(T1)["number"]
    doc = project / "docs" / "releases.md"
    _release_plan(project, rows=ROWS.replace("Parse the input", "Parse any input"))
    assert "Parse any input" in doc.read_text()
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.titled("0.1.0 — Parse any input")["number"] == number
    assert len(gh.milestones) == 2
    assert [c[2] for c in gh.milestone_writes] == ["--method=PATCH"]


def test_two_milestones_with_the_release_prefix_are_left_to_the_human(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _release_plan(project)
    gh = ReleaseGitHub(
        milestones=[
            {"number": 1, "title": "0.1.0 — old a", "state": "open"},
            {"number": 2, "title": "0.1.0 — old b", "state": "open"},
        ]
    )
    assert _run(gh) == 0
    assert {m["title"] for m in gh.milestones} == {"0.1.0 — old a", "0.1.0 — old b", T2}
    assert "0.1.0" in capsys.readouterr().err


def test_an_exact_title_with_another_prefix_match_is_left_alone(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _close_phase_01(project)
    _release_plan(project)
    gh = ReleaseGitHub(
        milestones=[
            {"number": 1, "title": T1, "state": "open"},
            {"number": 2, "title": "0.1.0 — an old goal", "state": "open"},
        ],
        prs=[_pr(12, "feat/1.1-parser", state="MERGED")],
    )
    assert _run(gh) == 0
    assert gh.titled(T1)["state"] == "open"  # not closed although phase 01 is Closed
    assert gh.prs[0]["milestone"] is None
    assert "#1, #2" in capsys.readouterr().err


def test_a_release_removed_from_the_table_warns_and_keeps_its_milestone(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _release_plan(project)
    gh = ReleaseGitHub()
    assert _run(gh) == 0
    _release_plan(project, rows="| 0.1.0 | 01, 02 | Parse the input |\n")
    gh.calls.clear()
    capsys.readouterr()
    assert _run(gh) == 0
    assert gh.titled(T2)["state"] == "open"  # never deleted nor closed
    assert gh.milestone_writes == []
    err = capsys.readouterr().err
    assert "WARN" in err and T2 in err
    assert gh.one("02")["values"]["Release"] == "0.1.0"
    gh.titled(T2)["state"] = "closed"  # closed by hand: still named
    capsys.readouterr()
    assert _run(gh) == 0
    assert T2 in capsys.readouterr().err


def test_a_plan_edited_while_it_is_read_is_not_used(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _release_plan(project)
    real = _releases.state

    def racing(root: Path) -> str:
        found = real(root)
        doc = root / "docs" / "releases.md"
        doc.write_text(doc.read_text().replace("Parse the input", "Unsealed goal"))
        return found

    monkeypatch.setattr(_releases, "state", racing)
    gh = ReleaseGitHub()
    assert _run(gh) == 0
    assert gh.rest_calls == [] and "Release" not in [f["name"] for f in gh.fields]
    assert "changed while it was read" in capsys.readouterr().err


def test_rows_off_the_grammar_and_missing_phases_warn_never_fail(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _release_plan(project, rows="| 0.1.0 | 01 | Parse the input |\n| 0.2.0 | 02-03 | Old |\n")
    gh = ReleaseGitHub()
    assert _run(gh) == 0
    assert [m["title"] for m in gh.milestones] == [T1]
    assert "Release" not in gh.one("02")["values"]
    err = capsys.readouterr().err
    assert "02-03" in err and "phase 02" in err


def test_an_old_table_reads_no_release_and_warns(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _release_plan(project, rows="")
    doc = project / "docs" / "releases.md"
    text = doc.read_text().replace("| release | phases | goal |", "| Version | Phases | Goal |")
    doc.write_text(text + "\n")
    review = project / "progress" / "releases_review.md"
    review.write_text("# Review\n\n**Verdict:** RELEASES_APPROVED\n")
    assert _releases.seal(project) == 0
    gh = ReleaseGitHub()
    assert _run(gh) == 0
    assert gh.milestones == []
    assert "WARN" in capsys.readouterr().err


# ── PRs ──────────────────────────────────────────────────────────────────────


def test_a_task_pr_gets_its_release_milestone_once(project: Path) -> None:
    _release_plan(project)
    gh = ReleaseGitHub(
        prs=[
            _pr(12, "feat/1.1-parser"),
            _pr(13, "feat/1.2-graph", milestone={"number": 99, "title": "by hand"}),
            _pr(40, "fix/iss-3-typo"),  # not a task's: the ISS lane has no milestone
            _pr(41, "feat/1.1-parser-old", state="CLOSED"),
        ]
    )
    assert _run(gh) == 0
    assert gh.prs[0]["milestone"] == {"number": gh.titled(T1)["number"], "title": T1}
    assert gh.prs[1]["milestone"] == {"number": 99, "title": "by hand"}  # never changed
    assert gh.prs[2]["milestone"] is None and gh.prs[3]["milestone"] is None
    assigns = [c for c in gh.milestone_writes if "/issues/" in c[4]]
    assert assigns == [
        ["gh", "api", "--method=PATCH", HOST, f"{REPO}/issues/12", "--field=milestone=1"]
    ]


def test_a_newer_closed_pr_does_not_hide_the_open_one(project: Path) -> None:
    _release_plan(project)
    gh = ReleaseGitHub(prs=[_pr(12, "feat/1.1-parser"), _pr(15, "feat/1.1-parser", state="CLOSED")])
    assert _run(gh) == 0
    assert gh.one("1.1")["values"]["PR"] == "#15"  # the PR field shows the latest
    assert gh.prs[0]["milestone"] is not None and gh.prs[1]["milestone"] is None


def test_a_truncated_pr_list_asks_the_task_branches_without_an_eligible_pr(
    project: Path,
) -> None:
    _release_plan(project)
    fillers = [
        _pr(n, f"other-{n}", state="MERGED", milestone={"title": "x"}) for n in range(2000, 3000)
    ]
    gh = ReleaseGitHub(
        prs=[*fillers, _pr(3000, "feat/1.1-parser", state="CLOSED"), _pr(5, "feat/1.1-parser")]
    )
    assert _run(gh) == 0
    assert gh.prs[-1]["milestone"] is not None  # #5, found by --head
    assert any(_opt(c, "head") == "feat/1.1-parser" for c in gh.calls)


def test_closed_prs_piled_on_a_branch_never_hide_its_merged_one(project: Path) -> None:
    _release_plan(project)
    fillers = [
        _pr(n, f"other-{n}", state="MERGED", milestone={"title": "x"}) for n in range(2000, 3000)
    ]
    closed = [_pr(n, "feat/1.1-parser", state="CLOSED") for n in range(3000, 3101)]
    gh = ReleaseGitHub(prs=[*fillers, *closed, _pr(5, "feat/1.1-parser", state="MERGED")])
    assert _run(gh) == 0
    assert gh.prs[-1]["milestone"] is not None  # #5, found by --state=merged


def test_the_extra_pr_lookups_only_run_for_milestones_and_only_warn(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fillers = [_pr(n, f"other-{n}", state="MERGED") for n in range(2000, 3000)]
    prs = [*fillers, _pr(3000, "feat/1.1-parser", state="CLOSED"), _pr(5, "feat/1.1-parser")]
    gh = ReleaseGitHub(prs=prs)
    assert _run(gh) == 0  # no release plan: the PR lookups are what they were
    assert not any(_opt(c, "state") in ("open", "merged") for c in gh.calls)
    _release_plan(project)
    gh2 = ReleaseGitHub(prs=[dict(pr) for pr in prs])
    real = gh2.__call__

    def flaky(argv: Sequence[str], timeout: float) -> project_sync.Result:
        if _opt(list(argv), "state") in ("open", "merged"):
            return project_sync.Result(1, "", "HTTP 502")
        return real(argv, timeout)

    assert project_sync.main([], runner=flaky) == 0
    assert gh2.one("1.1")["values"]["PR"] == "#3000"  # the PR field still synced
    assert gh2.prs[-1]["milestone"] is None
    assert "no PR gets a milestone" in capsys.readouterr().err


def test_an_unresolved_repository_fails_before_any_write(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _release_plan(project)
    gh = ReleaseGitHub()
    real = gh.__call__

    def no_repo(argv: Sequence[str], timeout: float) -> project_sync.Result:
        if list(argv[1:3]) == ["repo", "view"]:
            return project_sync.Result(1, "", "none of the git remotes point to a GitHub host")
        return real(argv, timeout)

    assert project_sync.main([], runner=no_repo) == 1
    assert gh.writes == [] and gh.items == {}
    assert "repo view" in capsys.readouterr().err


def test_a_milestone_github_silently_drops_fails_the_run(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _release_plan(project)
    gh = ReleaseGitHub(prs=[_pr(12, "feat/1.1-parser")], drop_assign=True)
    assert _run(gh) == 1
    assert "push access" in capsys.readouterr().err


def test_a_pr_closed_without_merge_gets_no_milestone(project: Path) -> None:
    _release_plan(project)
    gh = ReleaseGitHub(prs=[_pr(12, "feat/1.1-parser", state="CLOSED")])
    assert _run(gh) == 0
    assert gh.prs[0]["milestone"] is None


def test_pr_list_failure_skips_the_assignments_only(project: Path) -> None:
    _release_plan(project)
    gh = ReleaseGitHub(prs=[_pr(12, "feat/1.1-parser")])
    real = gh.__call__

    def flaky(argv: Sequence[str], timeout: float) -> project_sync.Result:
        if list(argv[1:3]) == ["pr", "list"]:
            return project_sync.Result(1, "", "no git remotes")
        return real(argv, timeout)

    assert project_sync.main([], runner=flaky) == 0
    assert len(gh.milestones) == 2
    assert gh.prs[0]["milestone"] is None


# ── closing ──────────────────────────────────────────────────────────────────


def _close_phase_01(root: Path) -> None:
    for sid in ("1.1.2", "1.2.1"):
        spec = root / f"docs/plan/phase-01-p01/{sid}-s.md"
        text = spec.read_text()
        spec.write_text(
            text.replace("status: in_progress", "status: done").replace(
                "status: pending", "status: done"
            )
        )
    _write_plan_sync(root)
    for name, verdict in (
        ("phase_review_01.md", "PHASE_APPROVED"),
        ("task_close_1.1.md", "TASK_CLOSE_APPROVED"),
        ("task_close_1.2.md", "TASK_CLOSE_APPROVED"),
        ("phase_close_01.md", "PHASE_CLOSE_APPROVED"),
    ):
        (root / "progress" / name).write_text(f"# Review\n\n**Verdict:** {verdict}\n")
    (root / "progress/plan_phase_01.sha256").write_text("x  docs/plan/phase-01-p01.md\n")


def test_a_release_closes_once_all_its_phases_are_closed_and_never_reopens(
    project: Path,
) -> None:
    _release_plan(project)
    gh = ReleaseGitHub()
    assert _run(gh) == 0
    assert gh.titled(T1)["state"] == "open"
    _close_phase_01(project)
    _release_plan(project)  # the roadmap seal may have moved: approve and seal again
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.one("01")["values"]["Status"] == "Closed"
    assert gh.titled(T1)["state"] == "closed"
    assert gh.titled(T2)["state"] == "open"
    close = [c for c in gh.milestone_writes if "--raw-field=state=closed" in c]
    assert len(close) == 1
    # work reopens in the plan: the milestone stays closed (the human reopens it)
    spec = project / "docs/plan/phase-01-p01/1.2.1-s.md"
    spec.write_text(spec.read_text().replace("status: done", "status: in_progress"))
    _write_plan_sync(project)
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.titled(T1)["state"] == "closed"
    assert gh.milestone_writes == []


# ── dry run, pages, failures ─────────────────────────────────────────────────


def test_dry_run_lists_milestones_and_assignments_and_writes_nothing(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _release_plan(project)
    gh = ReleaseGitHub(prs=[_pr(12, "feat/1.1-parser")])
    assert _run(gh, "--dry-run") == 0
    assert gh.writes == [] and gh.milestones == []
    out = capsys.readouterr().out
    assert f"would create milestone {T1}" in out
    assert f"would assign PR #12 to milestone {T1}" in out
    assert "would set 01 Release" in out


def test_every_milestone_page_is_read(project: Path) -> None:
    _release_plan(project)
    many = [{"number": n, "title": f"other {n}", "state": "closed"} for n in range(1, 150)]
    many.append({"number": 150, "title": T1, "state": "open"})
    gh = ReleaseGitHub(milestones=many)
    assert _run(gh) == 0
    assert len([m for m in gh.milestones if m["title"] == T1]) == 1
    pages = [c for c in gh.rest_calls if c[2] == "--method=GET"]
    assert len(pages) == 2


def test_a_broken_milestone_page_fails_the_run(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _release_plan(project)
    many = [{"number": n, "title": f"other {n}", "state": "closed"} for n in range(1, 120)]
    gh = ReleaseGitHub(milestones=many, broken_milestone_page=True)
    assert _run(gh) == 1
    assert gh.writes == [] and gh.items == {}  # every read comes before any write
    assert not (project / "progress" / "project_items").exists()
    assert "milestones" in capsys.readouterr().err


def test_a_milestone_write_failure_fails_and_the_next_run_converges(project: Path) -> None:
    _release_plan(project)
    gh = ReleaseGitHub()
    real = gh.__call__
    calls = {"n": 0}

    def flaky(argv: Sequence[str], timeout: float) -> project_sync.Result:
        if list(argv[2:3]) == ["--method=POST"]:
            calls["n"] += 1
            if calls["n"] == 2:
                raise subprocess.TimeoutExpired(list(argv), timeout)
        return real(argv, timeout)

    assert project_sync.main([], runner=flaky) == 1
    assert [m["title"] for m in gh.milestones] == [T1]
    assert _run(gh) == 0
    assert [m["title"] for m in gh.milestones] == [T1, T2]


# ── the Changelog field ──────────────────────────────────────────────────────


def _activate(root: Path) -> None:
    (root / ".harness").mkdir()
    (root / ".harness" / "changelog.json").write_text('{"finished": []}\n')


def test_changelog_field_says_whether_the_task_has_its_fragment(project: Path) -> None:
    _activate(project)
    (project / "changelog.d").mkdir()
    (project / "changelog.d" / "1.1.md").write_text("- none: internal\n")
    gh = ReleaseGitHub()
    assert _run(gh) == 0
    spec = gh.field_named("Changelog")
    assert spec["dataType"] == "SINGLE_SELECT"
    assert [o["name"] for o in spec["options"]] == ["yes", "no"]
    assert gh.one("1.1")["values"]["Changelog"] == "yes"
    assert gh.one("1.2")["values"]["Changelog"] == "no"
    assert "Changelog" not in gh.one("01")["values"]
    # consolidated into CHANGELOG.md (the fragment is gone): still yes
    (project / "changelog.d" / "1.1.md").unlink()
    (project / "CHANGELOG.md").write_text(
        "# Changelog\n\n## [Unreleased]\n<!-- changelog.d/1.1.md 0123456789ab -->\n"
    )
    gh.calls.clear()
    assert _run(gh) == 0
    assert gh.one("1.1")["values"]["Changelog"] == "yes"
    assert gh.writes == []


def test_no_changelog_field_without_the_activation(project: Path) -> None:
    (project / "changelog.d").mkdir()
    (project / "changelog.d" / "1.1.md").write_text("- none: internal\n")
    gh = ReleaseGitHub()
    assert _run(gh) == 0
    assert "Changelog" not in [f["name"] for f in gh.fields]
