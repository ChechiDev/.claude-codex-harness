"""The effective footprint of a line (step 6a of the parallel design): the `files:` its
leaves declare plus everything changed in its clone. Read-only: every call through
`footprint` asserts that origin, the refs, the index and the worktree are untouched.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import _parallel
import pytest
import test_parallel_check as check_tests
from conftest import Plan
from test_parallel_check import RUNNING_BRANCH, Repo

repo = check_tests.repo  # phase 01: 1.3 running on its branch, clean, at origin/main

DECLARED = "src/app/m131.py"


def _write(repo: Repo, rel: str, text: str = "x = 1\n") -> Path:
    path = repo.root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _commit(repo: Repo, message: str = "wip") -> None:
    repo.git("add", "-A")
    repo.git("commit", "-qm", message)


def _on_main(repo: Repo, *files: str) -> None:
    """Files that are already in origin/main when the line starts."""
    repo.git("switch", "-q", "main")
    for rel in files:
        _write(repo, rel, f"# {rel}\n" * 5)
    repo.commit_push("base files")
    repo.git("switch", "-q", RUNNING_BRANCH)
    repo.git("reset", "-q", "--hard", "main")


@pytest.fixture(autouse=True)
def _in_project(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    if "repo" in request.fixturenames:
        monkeypatch.chdir(request.getfixturevalue("repo").root)


def footprint(
    repo: Repo, line: str = "1.3", base: str = "refs/remotes/origin/main"
) -> _parallel.Footprint:
    """The footprint, with the final state checked against the one before the call."""
    before = repo.snapshot(), (repo.root / ".git/index").read_bytes()
    try:
        return _parallel.footprint(line, base)
    finally:
        index = (repo.root / ".git/index").read_bytes()  # before snapshot: it runs git
        assert index == before[1]
        assert repo.snapshot() == before[0]


def changed(repo: Repo) -> set[str]:
    return set(footprint(repo).changed)


# ── declared files ───────────────────────────────────────────────────────────


def test_a_clean_line_has_only_its_declared_files(repo: Repo) -> None:
    found = footprint(repo)
    assert found.line == "1.3"
    assert found.declared == {DECLARED}
    assert found.changed == frozenset()
    assert found.paths == {DECLARED}
    assert found.base == repo.git("rev-parse", "origin/main")


def test_declared_files_of_every_leaf_whatever_its_status(repo: Repo) -> None:
    repo.plan.sub("1.3.2", "pending").sub("1.4.1").sync()
    assert footprint(repo).declared == {DECLARED, "src/app/m132.py"}


def test_a_spec_not_synced_yet_is_still_declared(repo: Repo) -> None:
    spec = next(repo.root.glob("docs/plan/phase-01*/1.3.1-s.md"))
    spec.write_text(spec.read_text().replace("m131.py\n", "m131.py\n  - ./src/app//extra.py\n"))
    assert footprint(repo).declared == {DECLARED, "src/app/extra.py"}


def test_the_declared_files_of_an_issue_line(repo: Repo) -> None:
    repo.plan.issue(14).isub("ISS-14.1").sync()
    _commit(repo, "issue plan")
    repo.git("switch", "-qc", "fix/ISS-14-thing")
    assert footprint(repo, "ISS-14").declared == {"src/app/mISS-141.py"}


def test_a_new_line_without_specs_or_changes_is_empty(repo: Repo) -> None:
    repo.git("switch", "-qc", "feat/1.5-task-1-5", "main")
    assert footprint(repo, "1.5").paths == frozenset()


@pytest.mark.parametrize("line", ["1.9", "ISS-99", "nope"])
def test_an_unknown_line_is_an_error(repo: Repo, line: str) -> None:
    with pytest.raises(_parallel.ParallelError, match="does not exist"):
        footprint(repo, line)


def test_a_broken_spec_is_an_error(repo: Repo) -> None:
    next(repo.root.glob("docs/plan/phase-01*/1.3.1-s.md")).write_text("# nonsense\n")
    with pytest.raises(_parallel.ParallelError, match="docs/plan"):
        footprint(repo)


# ── commits since the base ───────────────────────────────────────────────────


def test_committed_changes(repo: Repo) -> None:
    _on_main(repo, "src/keep.py", "src/gone.py", "src/old.py")
    _write(repo, "src/new.py")
    _write(repo, "src/keep.py", "y = 2\n")
    repo.git("rm", "-q", "src/gone.py")
    repo.git("mv", "src/old.py", "src/renamed.py")
    _commit(repo)
    assert changed(repo) == {
        "src/new.py",
        "src/keep.py",
        "src/gone.py",
        "src/old.py",
        "src/renamed.py",
    }


def test_what_origin_main_gained_meanwhile_is_not_the_lines(repo: Repo) -> None:
    _write(repo, "src/mine.py")
    _commit(repo)
    repo.git("switch", "-q", "main")
    _write(repo, "src/theirs.py")
    repo.commit_push("theirs")
    repo.git("switch", "-q", RUNNING_BRANCH)
    assert changed(repo) == {"src/mine.py"}


def test_after_merging_origin_main_only_the_lines_changes_remain(repo: Repo) -> None:
    _write(repo, "src/mine.py")
    _commit(repo)
    repo.git("switch", "-q", "main")
    _write(repo, "src/theirs.py")
    repo.commit_push("theirs")
    repo.git("switch", "-q", RUNNING_BRANCH)
    repo.git("merge", "-q", "--no-edit", "origin/main")
    assert changed(repo) == {"src/mine.py"}


# ── the working tree ─────────────────────────────────────────────────────────


def test_staged_changes(repo: Repo) -> None:
    _on_main(repo, "src/keep.py", "src/gone.py", "src/old.py")
    _write(repo, "src/new.py")
    _write(repo, "src/keep.py", "y = 2\n")
    repo.git("add", "-A")
    repo.git("rm", "-q", "src/gone.py")
    repo.git("mv", "src/old.py", "src/renamed.py")
    assert changed(repo) == {
        "src/new.py",
        "src/keep.py",
        "src/gone.py",
        "src/old.py",
        "src/renamed.py",
    }


def test_a_staged_change_undone_in_the_worktree_still_counts(repo: Repo) -> None:
    _on_main(repo, "src/keep.py")
    original = (repo.root / "src/keep.py").read_text()
    _write(repo, "src/keep.py", "y = 2\n")
    repo.git("add", "src/keep.py")
    _write(repo, "src/keep.py", original)
    assert changed(repo) == {"src/keep.py"}


def test_unstaged_changes_and_deletions(repo: Repo) -> None:
    _on_main(repo, "src/keep.py", "src/gone.py")
    _write(repo, "src/keep.py", "y = 2\n")
    (repo.root / "src/gone.py").unlink()
    assert changed(repo) == {"src/keep.py", "src/gone.py"}


def test_untracked_files_one_by_one_and_no_ignored_ones(repo: Repo) -> None:
    _on_main(repo, "src/keep.py")
    _write(repo, ".git/info/exclude", "*.log\n")
    _write(repo, "src/pkg/a.py")
    _write(repo, "src/pkg/b.py")
    _write(repo, "src/pkg/debug.log")
    repo.git("config", "status.showUntrackedFiles", "no")
    assert changed(repo) == {"src/pkg/a.py", "src/pkg/b.py"}


@pytest.mark.parametrize("name", ["src/with space.py", "src/año/ñ.py", 'src/q"uote.py'])
@pytest.mark.parametrize("committed", [False, True])
def test_unusual_paths_come_as_they_are(repo: Repo, name: str, committed: bool) -> None:
    _write(repo, name)
    if committed:
        _commit(repo)
    assert changed(repo) == {name}


def test_a_name_that_is_not_utf8(repo: Repo) -> None:
    name = os.fsdecode(b"bad-\xff.py")
    _write(repo, name)
    assert changed(repo) == {name}


def test_a_stale_index_is_not_refreshed(repo: Repo) -> None:
    os.utime(repo.root / "harness.toml", (1, 1))
    assert changed(repo) == set()


# ── bookkeeping ──────────────────────────────────────────────────────────────


def test_bookkeeping_changes_are_left_out(repo: Repo) -> None:
    _write(repo, "progress/parallel.json", "{}\n")
    _write(repo, "progress/review_1.3.1.md")
    (repo.root / "feature_list.json").write_text("{}\n")
    _write(repo, "docs/plan/PLAN.md", "# changed\n")
    _write(repo, "docs/stack.md")
    _write(repo, "harness.toml", '[parallel]\ntests = "shared"\n')
    assert changed(repo) == {"docs/stack.md", "harness.toml"}


# ── a project inside a bigger repository ─────────────────────────────────────


def test_paths_are_relative_to_the_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "mono"
    project = root / "app"
    project.mkdir(parents=True)
    plan = Plan(project)
    plan.phase("01", "1.1").sub("1.1.1").sync()

    def git(*args: str) -> None:
        identity = ["-c", "user.name=a", "-c", "user.email=a@x"]
        subprocess.run(["git", *identity, *args], cwd=root, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("commit", "-qm", "init")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    git("switch", "-qc", "feat/1.1-task-1-1")
    (project / "new.py").write_text("x\n")
    (root / "shared.py").write_text("x\n")
    monkeypatch.chdir(project)
    assert _parallel.footprint("1.1").changed == {"new.py", "../shared.py"}


# ── never an empty footprint by failure ──────────────────────────────────────

BROKEN_GIT = """#!/bin/sh
for a in "$@"; do [ "$a" = "{command}" ] && {{ echo "fatal: broken" >&2; exit 128; }}; done
exec {git} "$@"
"""


@pytest.mark.parametrize(
    "command", ["status", "diff-tree", "merge-base", "ls-files", "rev-parse", "rev-list"]
)
def test_a_failing_git_is_an_error(
    repo: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    _write(repo, "src/mine.py")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    real = shutil.which("git")
    assert real
    check_tests._script(bin_dir / "git", BROKEN_GIT.format(command=command, git=real))
    path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
    with monkeypatch.context() as broken, pytest.raises(_parallel.ParallelError):
        broken.setenv("PATH", path)
        _parallel.footprint("1.3")


def test_a_base_that_does_not_exist_is_an_error(repo: Repo) -> None:
    with pytest.raises(_parallel.ParallelError, match="rev-parse|merge-base"):
        footprint(repo, base="origin/nope")


def test_a_base_without_common_history_is_an_error(repo: Repo) -> None:
    tree = repo.git("rev-parse", "HEAD^{tree}")
    orphan = repo.git("commit-tree", tree, "-m", "orphan")
    with pytest.raises(_parallel.ParallelError, match="rev-parse|merge-base"):
        footprint(repo, base=orphan)


@pytest.mark.parametrize("switch", [("main",), ("--detach",), ("-c", "feat/1.4-task-1-4")])
def test_a_clone_that_is_not_on_the_lines_branch_is_an_error(
    repo: Repo, switch: tuple[str, ...]
) -> None:
    repo.git("switch", "-q", *switch)
    with pytest.raises(_parallel.ParallelError, match="branch"):
        footprint(repo)


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_a_file_hidden_from_git_status_is_an_error(repo: Repo, flag: str) -> None:
    repo.git("update-index", flag, "harness.toml")
    with pytest.raises(_parallel.ParallelError, match="harness.toml"):
        footprint(repo)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any directory")
def test_an_unreadable_directory_is_an_error(repo: Repo) -> None:
    locked = _write(repo, "locked/a.py").parent
    locked.chmod(0o000)
    try:
        with pytest.raises(_parallel.ParallelError, match="status"):
            _parallel.footprint("1.3")
    finally:
        locked.chmod(0o755)


# ── Codex review ─────────────────────────────────────────────────────────────


def test_a_local_branch_named_origin_main_does_not_hide_commits(repo: Repo) -> None:
    _write(repo, "src/mine.py")
    _commit(repo)
    repo.git("branch", "origin/main", "HEAD")
    with pytest.raises(_parallel.ParallelError, match="ambiguous"):
        footprint(repo)


def test_a_change_reverted_by_a_later_commit_counts(repo: Repo) -> None:
    _on_main(repo, "src/shared.py")
    original = (repo.root / "src/shared.py").read_text()
    _write(repo, "src/shared.py", "y = 2\n")
    _write(repo, "src/brief.py")
    _commit(repo, "change")
    _write(repo, "src/shared.py", original)
    repo.git("rm", "-q", "src/brief.py")
    _commit(repo, "revert")
    assert changed(repo) == {"src/shared.py", "src/brief.py"}


def test_a_conflict_resolved_in_a_merge_counts(repo: Repo) -> None:
    _on_main(repo, "src/shared.py")
    _write(repo, "src/shared.py", "mine\n")
    _commit(repo)
    repo.git("switch", "-q", "main")
    _write(repo, "src/shared.py", "theirs\n")
    _write(repo, "src/theirs.py")
    repo.commit_push("theirs")
    repo.git("switch", "-q", RUNNING_BRANCH)
    repo.git("merge", "-q", "--no-edit", "-X", "ours", "origin/main")
    assert changed(repo) == {"src/shared.py"}


def test_a_name_that_only_looks_like_bookkeeping_counts(repo: Repo) -> None:
    _write(repo, "feature_list.json\n")
    assert changed(repo) == {"feature_list.json\n"}


def test_a_file_of_a_merged_unrelated_history_counts(repo: Repo) -> None:
    repo.git("switch", "-q", "--orphan", "other")
    _write(repo, "src/orphan.py")
    repo.git("add", "src/orphan.py")
    repo.git("commit", "-qm", "root")
    repo.git("switch", "-q", RUNNING_BRANCH)
    repo.git("merge", "-q", "--no-edit", "-s", "ours", "--allow-unrelated-histories", "other")
    assert changed(repo) == {"src/orphan.py"}


def test_a_config_git_cannot_read_is_an_error(repo: Repo, tmp_path: Path) -> None:
    repo.git("config", "core.attributesFile", str(_write(repo, ".git/x/attrs")))
    # Git reads the attributes only to compare contents, and a file whose stat data matches
    # an older index needs no comparing: a stat that does not match forces it.
    os.utime(repo.root / "harness.toml", (1, 1))
    locked = repo.root / ".git/x"
    locked.chmod(0o000)
    try:
        if os.geteuid() == 0:
            pytest.skip("root reads any file")
        with pytest.raises(_parallel.ParallelError, match="unable to access"):
            _parallel.footprint("1.3")
    finally:
        locked.chmod(0o755)


def test_a_fatal_message_with_a_zero_exit_is_an_error(repo: Repo) -> None:
    repo.git("config", "core.fsmonitor", str(repo.root / "no-such-hook"))
    with pytest.raises(_parallel.ParallelError, match="cannot"):
        _parallel.footprint("1.3")


# `git` whose merge-base is followed by a background fetch that moves the base ref.
MOVING_BASE = """#!/bin/sh
if [ "$1" = "merge-base" ]; then
  {git} "$@"; rc=$?
  {git} update-ref refs/remotes/origin/main HEAD
  exit $rc
fi
exec {git} "$@"
"""


def test_a_base_that_moves_during_the_call_hides_nothing(
    repo: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _on_main(repo, "src/shared.py")
    original = (repo.root / "src/shared.py").read_text()
    _write(repo, "src/shared.py", "y = 2\n")
    _commit(repo, "change")
    _write(repo, "src/shared.py", original)
    _commit(repo, "revert")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    real = shutil.which("git")
    assert real
    check_tests._script(bin_dir / "git", MOVING_BASE.format(git=real))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    assert _parallel.footprint("1.3").changed == {"src/shared.py"}


# `git` where a commit lands right before the working tree is read.
COMMIT_BEFORE_STATUS = """#!/bin/sh
if [ "$1" = "--no-optional-locks" ]; then
  {git} add -A && {git} -c user.name=a -c user.email=a@x commit -qm late
fi
exec {git} "$@"
"""


def test_a_commit_landing_during_the_call_is_an_error(
    repo: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(repo, "src/late.py")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    real = shutil.which("git")
    assert real
    check_tests._script(bin_dir / "git", COMMIT_BEFORE_STATUS.format(git=real))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    with pytest.raises(_parallel.ParallelError, match="HEAD moved"):
        _parallel.footprint("1.3")
