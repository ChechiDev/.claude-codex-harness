"""`_parallel.py check <running> <new>` (step 5 of the parallel design): rules C1-C3 and C9.

The command is read-only: every run through `Repo.check` asserts that origin, the local
refs and the project files are exactly as before.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import _config
import _parallel_registry
import pytest
from _parallel_registry import Line, Registry
from conftest import TOOLKIT, Plan

MATRIX_OK = (
    "## Traceability\n\n| Point | Test | Status |\n|---|---|---|\n"
    "| goal: g. | tests/acceptance/test_1.1.1.py::test_ac1_works | met |\n"
)
ISOLATED = '[parallel]\ntests = "isolated"\n'
RUNNING_BRANCH = "feat/1.3-task-1-3"
TOKENS = ("11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222")

FAKE_GH = """#!/usr/bin/env python3
import json, os, sys

state = json.loads(open(os.environ["FAKE_GH_STATE"]).read())
args = sys.argv[1:]
if state.get("fail"):
    print("gh: network down", file=sys.stderr)
    sys.exit(1)
if args[:2] == ["pr", "list"]:
    print(json.dumps([{"headRefName": h} for h in state["prs"]]))
elif args[:2] == ["api", "user"]:
    print(state["me"])
elif args[:2] == ["issue", "view"]:
    issue = state["issues"][args[2]]
    print(json.dumps({
        "number": int(args[2]), "title": issue["title"], "state": issue.get("state", "OPEN"),
        "labels": [{"name": n} for n in issue["labels"]],
        "assignees": [{"login": a} for a in issue.get("assignees", [])],
        "body": "", "url": "https://github.com/acme/app/issues/" + args[2],
    }))
else:
    sys.exit("fake gh: unsupported " + " ".join(args))
"""

# `git` that fails on ls-remote only: origin unreachable at read time.
BROKEN_LS_REMOTE = """#!/bin/sh
[ "$1" = "ls-remote" ] && {{ echo "fatal: could not read from remote" >&2; exit 128; }}
exec {git} "$@"
"""


def _script(path: Path, text: str) -> Path:
    path.write_text(text)
    path.chmod(0o755)
    return path


@dataclass
class Repo:
    plan: Plan
    origin: Path
    state: Path
    env: dict[str, str]

    @property
    def root(self) -> Path:
        return self.plan.root

    def git(self, *args: str) -> str:
        res = subprocess.run(
            ["git", *args], cwd=self.root, text=True, capture_output=True, env=self.env
        )
        assert res.returncode == 0, res.stderr
        return res.stdout.strip()

    def commit_push(self, message: str = "wip") -> None:
        self.git("add", "-A")
        self.git("commit", "-qm", message, "--allow-empty")
        self.git("push", "-q", "origin", "HEAD:main")
        self.git("fetch", "-q", "origin")

    def gh_state(self, **changes: Any) -> None:
        data = json.loads(self.state.read_text())
        data.update(changes)
        self.state.write_text(json.dumps(data))

    def issue(self, n: int, **fields: Any) -> None:
        issue = {"title": f"Fix thing {n}", "labels": ["bug", "priority:next"], **fields}
        data = json.loads(self.state.read_text())
        data["issues"][str(n)] = issue
        self.state.write_text(json.dumps(data))

    def claim(self, name: str, token: str = "bob host 1") -> None:
        """A claim tag in origin only, as another clone would leave it."""
        self.git("tag", "-a", "-f", f"claim/{name}", "-m", token, "origin/main")
        self.git("push", "-q", "origin", f"refs/tags/claim/{name}")
        self.git("tag", "-d", f"claim/{name}")

    def own_claim(self, n: int) -> None:
        token = "alice host 1"
        self.claim(f"ISS-{n}", token)
        (self.root / f".git/harness-claim-ISS-{n}").write_text(json.dumps({"token": token}))

    def snapshot(self) -> tuple[str, str, dict[str, str]]:
        origin = self.git("--git-dir", str(self.origin), "for-each-ref")
        local = "\n".join(
            line
            for line in self.git("for-each-ref").splitlines()
            if "\trefs/harness/claim/" not in line  # the caches of the claim and pair readers
            and "\trefs/harness/cache/" not in line
        )
        files = {
            p.relative_to(self.root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in self.root.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(self.root).parts
        }
        return origin, local, files

    def check(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        before = self.snapshot()
        res = subprocess.run(
            ["python3", str(TOOLKIT / "lib/_parallel.py"), "check", *args],
            cwd=self.root,
            text=True,
            capture_output=True,
            env={**self.env, **env},
            check=False,
        )
        assert self.snapshot() == before
        assert "Traceback" not in res.stderr, res.stderr
        return res

    def refused(self, *args: str, **env: str) -> str:
        res = self.check(*args, **env)
        assert res.returncode == 1, res.stdout + res.stderr
        assert "[FAIL]" in res.stdout and "parallel: " in res.stdout and " → " in res.stdout
        return res.stdout

    def allowed(self, *args: str, **env: str) -> str:
        res = self.check(*args, **env)
        assert res.returncode == 0, res.stdout + res.stderr
        return res.stdout


def _close(repo: Repo, tid: str) -> None:
    (repo.root / "progress" / f"task_close_{tid}.md").write_text(
        f"# Task close\n\n**Verdict:** TASK_CLOSE_APPROVED\n\n{MATRIX_OK}"
    )


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    """Phase 01 in the task flow: 1.1 closed, 1.2 pending, 1.3 running, 1.4-1.5 pending."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    state = tmp_path / "gh.json"
    state.write_text(json.dumps({"me": "alice", "prs": [], "issues": {}}))
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "GIT_AUTHOR_NAME": "alice",
        "GIT_AUTHOR_EMAIL": "alice@x",
        "GIT_COMMITTER_NAME": "alice",
        "GIT_COMMITTER_EMAIL": "alice@x",
        "HARNESS_GH": str(_script(tmp_path / "gh", FAKE_GH)),
        "FAKE_GH_STATE": str(state),
    }
    root = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(origin), str(root)], check=True, env=env)
    plan = Plan(root)
    plan.phase("01", "1.1", "1.2", "1.3", "1.4", "1.5").phase("02", "2.1")
    plan.approve_roadmap().sync()
    assert plan.run_py("_guard.py", "seal", "roadmap").returncode == 0
    plan.approve_phase("01")
    res = plan.run_py("_guard.py", "seal", "phase", "01")
    assert res.returncode == 0, res.stdout + res.stderr
    plan.sub("1.3.1", "in_progress").sync()
    plan.config(ISOLATED)
    work = Repo(plan, origin, state, env)
    _close(work, "1.1")
    work.commit_push("init")
    work.git("switch", "-q", "-c", RUNNING_BRANCH)
    return work


# ── allowed ──────────────────────────────────────────────────────────────────


def test_gaps_are_allowed_and_listed_as_skipped(repo: Repo) -> None:
    out = repo.allowed("1.3", "1.5")
    assert "[OK]" in out
    assert "1.5 can go with 1.3 (skipped: 1.2, 1.4)" in out


def test_the_new_task_may_have_a_lower_number(repo: Repo) -> None:
    assert "1.2 can go with 1.3" in repo.allowed("1.3", "1.2")


def test_a_branch_of_task_11_5_does_not_count_as_task_1_5(repo: Repo) -> None:
    repo.git("branch", "feat/11.5-other")
    repo.allowed("1.3", "1.5")


def test_open_prs_and_tags_that_are_no_line_are_ignored(repo: Repo) -> None:
    repo.gh_state(prs=["chore/project-setup", "release/v1.2-rc"])
    repo.git("tag", "v1.0")
    repo.git("push", "-q", "origin", "v1.0")
    repo.allowed("1.3", "1.5")


# ── C1: the two slots ────────────────────────────────────────────────────────


def _register(repo: Repo, *lines: str) -> None:
    """A pair in origin, as another clone would leave it."""
    entries = tuple(
        Line("issue" if name.startswith("ISS") else "task", name, f"x/{name}-x", owner, "a" * 12, t)
        for name, owner, t in zip(lines, ("ana", "bea"), TOKENS, strict=True)
    )
    first, second = entries
    found = Registry("01", repo.git("rev-parse", "origin/main"), (first, second))
    with contextlib.chdir(repo.root):
        made = _parallel_registry._make_tag(found)
        assert _parallel_registry._push("", made.oid).returncode == 0


@pytest.mark.parametrize("lines", [("1.2", "1.4"), ("1.3", "1.4"), ("ISS-7", "1.5")])
def test_c1_another_registered_pair_is_refused(repo: Repo, lines: tuple[str, str]) -> None:
    _register(repo, *lines)
    out = repo.refused("1.3", "1.5")
    for line in set(lines) - {"1.3", "1.5"}:
        assert f"at most 2 lines per repository: {line} is already open (pair)" in out


def test_c1_the_registered_pair_itself_is_no_third_line(repo: Repo) -> None:
    _register(repo, "1.3", "1.5")
    repo.allowed("1.3", "1.5")


def test_c1_an_unreadable_registry_is_refused(repo: Repo) -> None:
    repo.git("tag", "-a", "harness/parallel", "-m", "{}", "origin/main")
    repo.git("push", "-q", "origin", "refs/tags/harness/parallel:refs/harness/parallel")
    repo.git("tag", "-d", "harness/parallel")
    assert "the registry in origin cannot be read" in repo.refused("1.3", "1.5")


@pytest.mark.parametrize(("claim", "line"), [("ISS-9", "ISS-9"), ("task-1.4", "1.4")])
def test_c1_a_third_line_by_claim_is_refused(repo: Repo, claim: str, line: str) -> None:
    repo.claim(claim)
    out = repo.refused("1.3", "1.5")
    assert f"at most 2 lines per repository: {line} is already open (claim)" in out


@pytest.mark.parametrize(
    ("head", "line"), [("feat/1.4-task-1-4", "1.4"), ("fix/ISS-9-thing", "ISS-9")]
)
def test_c1_a_third_line_by_open_pr_is_refused(repo: Repo, head: str, line: str) -> None:
    repo.gh_state(prs=[head])
    out = repo.refused("1.3", "1.5")
    assert f"at most 2 lines per repository: {line} is already open (open PR)" in out


def test_c1_a_claim_and_a_pr_of_one_issue_are_one_line(repo: Repo) -> None:
    repo.claim("ISS-9")
    repo.gh_state(prs=["fix/ISS-9-thing"])
    out = repo.refused("1.3", "1.5")
    assert out.count("ISS-9") == 1
    assert "(claim, open PR)" in out


def test_c2_a_new_task_that_somebody_claimed_is_refused(repo: Repo) -> None:
    repo.claim("task-1.5")
    assert "task 1.5 is already claimed" in repo.refused("1.3", "1.5")


def test_c1_claims_of_the_pair_itself_do_not_count(repo: Repo) -> None:
    repo.claim("task-1.3", "alice host 1")
    repo.allowed("1.3", "1.5")


# ── C2: shape of the pair ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (("1.3", "1.3"), "needs two different lines"),
        (("ISS-1", "ISS-2"), "two issues cannot pair"),
        (("1.3", "1.9"), "task 1.9 does not exist"),
        (("1.3", "2.1"), "are not in the same phase"),
        (("1.3", "1.1"), "task 1.1 is not pending"),
    ],
)
def test_c2_shape(repo: Repo, args: tuple[str, str], message: str) -> None:
    assert message in repo.refused(*args)


def test_c2_a_phase_outside_the_task_flow_is_refused(repo: Repo) -> None:
    (repo.root / "progress/plan_phase_01.sha256").write_text(
        "0" * 64 + "  docs/plan/phase-01-p01/1.1.1-s.md\n"
    )
    assert "phase 01 is not in the task flow" in repo.refused("1.3", "1.5")


def test_c2_a_task_closed_only_in_origin_main_is_refused(repo: Repo) -> None:
    repo.git("switch", "-q", "main")
    _close(repo, "1.5")
    repo.commit_push("close 1.5 elsewhere")
    repo.git("switch", "-q", RUNNING_BRANCH)
    assert not (repo.root / "progress/task_close_1.5.md").exists()
    assert "task 1.5 is not pending" in repo.refused("1.3", "1.5")


def test_c2_a_stale_origin_main_is_refused(repo: Repo) -> None:
    other = repo.root.parent / "other"
    subprocess.run(["git", "clone", "-q", str(repo.origin), str(other)], check=True, env=repo.env)
    for args in (["commit", "-qm", "x", "--allow-empty"], ["push", "-q", "origin", "main"]):
        subprocess.run(["git", *args], cwd=other, check=True, env=repo.env)
    assert "origin/main here is out of date" in repo.refused("1.3", "1.5")


def test_c2_a_new_task_with_specs_is_refused(repo: Repo) -> None:
    repo.plan.sub("1.5.1").sync()
    assert "task 1.5 already has subtask specs" in repo.refused("1.3", "1.5")


@pytest.mark.parametrize("branch", ["feat/1.5-task-1-5", "feat/1.5-renamed", "wip/1.5-mine"])
@pytest.mark.parametrize("where", ["local", "origin"])
def test_c2_a_new_task_with_a_branch_is_refused(repo: Repo, branch: str, where: str) -> None:
    repo.git("branch", branch)
    if where == "origin":
        repo.git("push", "-q", "origin", branch)
        repo.git("branch", "-qD", branch)
    assert f"task 1.5 already has a branch ({branch})" in repo.refused("1.3", "1.5")


@pytest.mark.parametrize("member", ["1.3", "1.5"])
def test_c2_a_member_with_an_open_pr_is_refused(repo: Repo, member: str) -> None:
    repo.gh_state(prs=[f"feat/{member}-task-{member.replace('.', '-')}"])
    assert f"{member} already has an open PR" in repo.refused("1.3", "1.5")


def test_c2_a_custom_branch_pattern_is_recognised(repo: Repo) -> None:
    repo.plan.config(ISOLATED + '[git]\nbranch = "work/t{task}/{slug}"\n')
    repo.gh_state(prs=["work/t1.4/old-title"])
    assert "1.4 is already open (open PR)" in repo.refused("1.3", "1.5")


# ── C3: issues ───────────────────────────────────────────────────────────────


def test_c3_a_startable_issue_pairs_with_the_running_task(repo: Repo) -> None:
    repo.issue(14)
    assert "ISS-14 can go with 1.3" in repo.allowed("1.3", "ISS-14")


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"labels": ["bug", "priority:next", "needs-info"]}, "is parked"),
        ({"assignees": ["bob"]}, "is already in progress"),
        ({"state": "CLOSED"}, "is closed"),
    ],
)
def test_c3_a_non_startable_issue_is_refused(
    repo: Repo, fields: dict[str, Any], message: str
) -> None:
    repo.issue(14, **fields)
    assert message in repo.refused("1.3", "ISS-14")


def test_c3_a_new_issue_already_claimed_is_refused(repo: Repo) -> None:
    repo.issue(14)
    repo.claim("ISS-14")
    assert "issue ISS-14 is already claimed" in repo.refused("1.3", "ISS-14")


def test_c3_a_running_issue_with_our_claim_pairs_with_a_task(repo: Repo) -> None:
    repo.own_claim(14)
    assert "1.5 can go with ISS-14" in repo.allowed("ISS-14", "1.5")


@pytest.mark.parametrize("claimed", [False, True])
def test_c3_a_running_issue_without_our_claim_is_refused(repo: Repo, claimed: bool) -> None:
    if claimed:
        repo.claim("ISS-14")
    assert "issue ISS-14 is not claimed by this clone" in repo.refused("ISS-14", "1.5")


def test_c3_a_running_issue_with_an_open_pr_is_refused(repo: Repo) -> None:
    repo.own_claim(14)
    repo.gh_state(prs=["fix/ISS-14-thing"])
    assert "ISS-14 already has an open PR" in repo.refused("ISS-14", "1.5")


# ── C9: shared services ──────────────────────────────────────────────────────


@pytest.mark.parametrize("toml", ["", '[parallel]\ntests = "shared"\n', "[parallel]\n"])
def test_c9_one_machine_needs_isolated_tests(repo: Repo, toml: str) -> None:
    repo.plan.config(toml)
    assert "would share databases and ports" in repo.refused("1.3", "1.5")


def test_c9_does_not_apply_to_another_person(repo: Repo) -> None:
    repo.plan.config("")
    repo.allowed("1.3", "1.5", "--for", "bea")


def test_c9_an_invalid_value_fails_closed(repo: Repo) -> None:
    repo.plan.config('[parallel]\ntests = "yes"\n')
    assert "[parallel] tests must be one of" in repo.refused("1.3", "1.5")


def test_config_parallel_tests(tmp_path: Path) -> None:
    assert _config.load(tmp_path).parallel_tests == "shared"
    (tmp_path / "harness.toml").write_text(ISOLATED)
    assert _config.load(tmp_path).parallel_tests == "isolated"
    (tmp_path / "harness.toml").write_text('[parallel]\ntest = "isolated"\n')
    with pytest.raises(_config.ConfigError, match="unknown key"):
        _config.load(tmp_path)


# ── origin and gh failures ───────────────────────────────────────────────────


def test_an_unreachable_origin_is_refused(repo: Repo) -> None:
    repo.git("remote", "set-url", "origin", str(repo.root.parent / "gone.git"))
    assert "cannot reach origin" in repo.refused("1.3", "1.5")


def test_a_failing_ls_remote_is_refused(repo: Repo, tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    real = shutil.which("git")
    assert real
    _script(bin_dir / "git", BROKEN_LS_REMOTE.format(git=real))
    path = f"{bin_dir}{os.pathsep}{repo.env['PATH']}"
    assert "cannot reach origin" in repo.refused("1.3", "1.5", PATH=path)


def test_a_failing_gh_is_refused(repo: Repo) -> None:
    repo.gh_state(fail=True)
    assert "gh pr list failed" in repo.refused("1.3", "1.5")


def test_a_missing_gh_is_refused(repo: Repo, tmp_path: Path) -> None:
    repo.refused("1.3", "1.5", HARNESS_GH=str(tmp_path / "no-gh"))


def test_without_origin_it_does_nothing(repo: Repo, tmp_path: Path) -> None:
    repo.git("remote", "remove", "origin")
    res = repo.check("1.3", "1.5", HARNESS_GH=str(tmp_path / "no-gh"))
    assert res.returncode == 0, res.stdout + res.stderr
    assert "[SKIP]" in res.stdout and "no origin remote" in res.stdout


@pytest.mark.parametrize("args", [(), ("1.3",), ("1.3", "nope"), ("1.3", "1.5", "--for")])
def test_bad_usage(repo: Repo, args: tuple[str, ...]) -> None:
    assert repo.check(*args).returncode == 2


# ── Codex review ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("answer", ["", "{}", "null"])
def test_an_unreadable_pr_list_is_refused(repo: Repo, tmp_path: Path, answer: str) -> None:
    gh = _script(tmp_path / "odd-gh", f"#!/bin/sh\necho '{answer}'\n")
    assert "gh pr list gave no list" in repo.refused("1.3", "1.5", HARNESS_GH=str(gh))


def test_an_unreadable_plan_in_origin_main_is_refused(repo: Repo) -> None:
    repo.git("switch", "-q", "main")
    good = (repo.root / "feature_list.json").read_text()
    (repo.root / "feature_list.json").write_text("{broken")
    repo.commit_push("broken plan")
    repo.git("switch", "-q", RUNNING_BRANCH)
    (repo.root / "feature_list.json").write_text(good)
    assert "feature_list.json of origin/main" in repo.refused("1.3", "1.5")


def test_c2_a_spec_not_synced_yet_counts(repo: Repo) -> None:
    (repo.root / "docs/plan/phase-01-p01/1.5.1-new.md").write_text("# 1.5.1\n")
    assert "task 1.5 already has subtask specs" in repo.refused("1.3", "1.5")


def test_c3_for_checks_the_issue_against_the_other_person(repo: Repo) -> None:
    repo.issue(14, assignees=["bea"])
    repo.allowed("1.3", "ISS-14", "--for", "bea")
    repo.issue(14, assignees=["alice"])
    assert "already in progress" in repo.refused("1.3", "ISS-14", "--for", "bea")


def test_c3_a_claim_being_released_is_not_a_running_issue(repo: Repo) -> None:
    repo.own_claim(14)
    path = repo.root / ".git/harness-claim-ISS-14"
    path.write_text(json.dumps({**json.loads(path.read_text()), "releasing": True}))
    assert "is being released" in repo.refused("ISS-14", "1.5")


def test_c1_an_unrelated_claim_tag_is_ignored(repo: Repo) -> None:
    repo.claim("deployment")
    repo.allowed("1.3", "1.5")


def _merge_to_main(repo: Repo, path: str, text: str) -> None:
    """Another clone's commit in origin/main that the running branch does not have."""
    repo.git("switch", "-q", "main")
    (repo.root / path).write_text(text)
    repo.commit_push(f"add {path}")
    repo.git("switch", "-q", RUNNING_BRANCH)


def test_c2_a_spec_only_in_origin_main_counts(repo: Repo) -> None:
    _merge_to_main(repo, "docs/plan/phase-01-p01/1.5.1-new.md", "# 1.5.1\n")
    assert "task 1.5 already has subtask specs" in repo.refused("1.3", "1.5")


def test_c2_an_unreadable_close_verdict_is_refused(repo: Repo) -> None:
    _merge_to_main(repo, "progress/task_close_1.5.md", "**Verdict:** TASK_CLOSE_APPROVED\n")
    blob = repo.git("rev-parse", "origin/main:progress/task_close_1.5.md")
    obj = repo.root / ".git/objects" / blob[:2] / blob[2:]
    obj.unlink()
    assert "git show" in repo.refused("1.3", "1.5")


def test_c1_a_retitled_task_keeps_both_ticket_branches(repo: Repo) -> None:
    data = json.loads((repo.root / "feature_list.json").read_text())
    task = next(t for t in data["features"] if t["id"] == "1.4")
    task.update(ticket="T-4", title="New title")
    (repo.root / "feature_list.json").write_text(json.dumps(data))
    merged = json.loads(repo.git("show", "origin/main:feature_list.json"))
    next(t for t in merged["features"] if t["id"] == "1.4").update(ticket="T-4", title="Old")
    local = (repo.root / "feature_list.json").read_text()
    repo.git("checkout", "-q", "--", "feature_list.json")
    _merge_to_main(repo, "feature_list.json", json.dumps(merged))
    (repo.root / "feature_list.json").write_text(local)
    repo.plan.config(ISOLATED + '[git]\nbranch = "feature/{ticket}-{slug}"\n')
    repo.gh_state(prs=["feature/T-4-new-title"])
    assert "1.4 is already open (open PR)" in repo.refused("1.3", "1.5")


def test_a_broken_origin_plan_refuses_a_task_and_issue_pair(repo: Repo) -> None:
    good = (repo.root / "feature_list.json").read_text()
    _merge_to_main(repo, "feature_list.json", "{broken")
    (repo.root / "feature_list.json").write_text(good)
    repo.issue(14)
    assert "feature_list.json of origin/main" in repo.refused("1.3", "ISS-14")
