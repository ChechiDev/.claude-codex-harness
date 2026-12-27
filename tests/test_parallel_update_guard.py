"""The scope of a subtask while a merge of the pair is stopped (parallel design, §4): make
check runs before the commit, so what main brought must not count as written here. Anything
else is out of scope as ever. Real `_guard.py integrity`, in the project of the guard tests."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import DECLARED, Project, bash_payload
from test_parallel_guard import BLOCKED, alone, bash, git, pair, refused, save_state, write

__all__ = ["alone", "pair"]  # fixtures of the module of the guard

LEFT = ".git/harness-parallel-merging"
SHARED = "src/pkg/shared.py"
BROUGHT = ("src/pkg/new.py", "src/pkg/gone.py", "src/pkg/mode.py", "src/pkg/both.py")
LINES = "a\nb\nc\nd\ne\nf\ng\nh\n"


def rest_tree(root: Path) -> str:
    """The tree of the index without its files in conflict."""
    index = root / ".git/rest-index"
    shutil.copy(root / ".git/index", index)
    env = {**os.environ, "GIT_INDEX_FILE": str(index)}
    for args in (("update-index", "--force-remove", SHARED), ("write-tree",)):
        res = subprocess.run(
            ["git", *args], cwd=root, env=env, check=True, capture_output=True, text=True
        )
    index.unlink()
    return res.stdout.strip()


def save_left(root: Path, **over: object) -> None:
    left = {
        "v": 1,
        "head": git(root, "rev-parse", "HEAD"),
        "merge_head": git(root, "rev-parse", "MERGE_HEAD"),
        "tree": rest_tree(root),
        **over,
    }
    (root / LEFT).write_text(json.dumps(left))


@pytest.fixture
def stopped(pair: Project) -> Project:
    """main added, removed, changed the mode of and edited files that no subtask of this
    line declares; both sides edited one that git merges alone and one that it cannot."""
    root = pair.root
    for rel in ("src/pkg/gone.py", "src/pkg/mode.py", SHARED):
        pair.write(rel, "x = 0\n")
    pair.write("src/pkg/both.py", LINES)
    pair.write("src/pkg/still.py", "x = 0\n")
    pair.commit_all("before")
    git(root, "switch", "-q", "-c", "feat/1.3-a")
    pair.write(SHARED, "x = 1\n")
    pair.write("src/pkg/both.py", f"ours\n{LINES}")
    pair.commit_all("ours")
    git(root, "switch", "-q", "main")
    pair.write(SHARED, "x = 2\n")
    pair.write("src/pkg/both.py", f"{LINES}theirs\n")
    pair.write("src/pkg/new.py", "x = 0\n")
    (root / "src/pkg/gone.py").unlink()
    (root / "src/pkg/mode.py").chmod(0o755)
    pair.commit_all("theirs")
    git(root, "push", "-q", "origin", "main")
    git(root, "switch", "-q", "feat/1.3-a")
    subprocess.run(["git", "merge", "--no-commit", "main"], cwd=root, capture_output=True)
    save_state(root)
    save_left(root)
    pair.write(SHARED, "x = 3\n")
    return pair


def stray(project: Project) -> set[str]:
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project.root)}
    guard = str(project.root / "harness/_guard.py")
    res = subprocess.run(
        ["python3", guard, "integrity"], cwd=project.root, env=env, capture_output=True, text=True
    )
    told = " changed outside the declared files"
    assert "Traceback" not in res.stderr, res.stderr
    assert told in res.stdout or "src/ changes are within" in res.stdout, res.stdout
    return {line.split()[1] for line in res.stdout.splitlines() if told in line}


@pytest.mark.parametrize("staged", [False, True])
def test_what_the_merge_brought_is_in_scope(stopped: Project, staged: bool) -> None:
    if staged:
        git(stopped.root, "add", "-A")
    assert stray(stopped) == set()
    stopped.write(DECLARED, "x = 9\n")
    assert stray(stopped) == set()


@pytest.mark.parametrize("staged", [False, True])
@pytest.mark.parametrize("rel", [*BROUGHT, "src/pkg/still.py", "src/pkg/mine.py"])
def test_a_change_after_the_merge_is_not(stopped: Project, rel: str, staged: bool) -> None:
    stopped.write(rel, "x = 'mine'\n")
    if staged:
        git(stopped.root, "add", "-A")
    assert stray(stopped) == {rel}


def test_a_staged_change_undone_only_in_the_file_is_not_excused(stopped: Project) -> None:
    for rel in ("src/pkg/new.py", "src/pkg/both.py"):
        kept = (stopped.root / rel).read_text()
        stopped.write(rel, "x = 'mine'\n")
        git(stopped.root, "add", rel)
        stopped.write(rel, kept)
    assert stray(stopped) == {"src/pkg/new.py", "src/pkg/both.py"}


def test_neither_is_a_mode_nor_a_removal(stopped: Project) -> None:
    (stopped.root / "src/pkg/mode.py").chmod(0o644)
    (stopped.root / "src/pkg/still.py").unlink()
    git(stopped.root, "reset", "-q", "--", "src/pkg/new.py")  # there, and out of the index
    assert stray(stopped) == {f"src/pkg/{name}.py" for name in ("still", "new", "mode")}


def test_a_link_to_a_file_the_merge_brought_is_not_that_file(stopped: Project) -> None:
    (stopped.root / "src/pkg/alias.py").symlink_to("new.py")
    assert stray(stopped) != set()


ALL = {*BROUGHT, SHARED}


@pytest.mark.parametrize(
    "over",
    [
        {"head": "0" * 40},
        {"merge_head": "0" * 40},
        {"tree": ""},
        {"tree": "0" * 40},
        {"tree": "HEAD"},
        {"v": 2},
        {"more": 1},
    ],
    ids=str,
)
def test_a_tree_of_another_merge_excuses_nothing(stopped: Project, over: dict[str, object]) -> None:
    save_left(stopped.root, **over)
    assert stray(stopped) == ALL


@pytest.mark.parametrize("text", [None, "", "not json", "[]", "null"])
def test_a_missing_or_broken_file_excuses_nothing(stopped: Project, text: str | None) -> None:
    (stopped.root / LEFT).unlink()
    if text is not None:
        (stopped.root / LEFT).write_text(text)
    assert stray(stopped) == ALL


@pytest.mark.parametrize("over", [{"head": "0" * 40}, {"merge_head": "0" * 40}], ids=str)
def test_it_needs_the_saved_state_too(stopped: Project, over: dict[str, object]) -> None:
    save_state(stopped.root, **over)
    assert stray(stopped) == ALL


def test_it_needs_a_merge_of_origin_main(stopped: Project) -> None:
    git(stopped.root, "update-ref", "refs/remotes/origin/main", "main~1")
    assert stray(stopped) == ALL


def test_it_needs_the_merge(stopped: Project) -> None:
    git(stopped.root, "merge", "--quit")
    assert stray(stopped) == ALL


def test_it_needs_the_pair(stopped: Project) -> None:
    git(stopped.root, "update-ref", "-d", "refs/harness/cache/parallel")
    assert stray(stopped) == ALL


@pytest.mark.parametrize("name", ["conftest.py", "rules.mk"])
def test_a_sealed_input_is_never_excused(stopped: Project, name: str) -> None:
    """Brought by main, or in conflict: it is changed by its own gate only."""
    root = stopped.root
    git(root, "merge", "--abort")
    git(root, "switch", "-q", "main")
    stopped.write(f"src/pkg/{name}", "# x\n")
    stopped.commit_all("sealed")
    git(root, "push", "-q", "origin", "main")
    git(root, "switch", "-q", "feat/1.3-a")
    subprocess.run(["git", "merge", "--no-commit", "main"], cwd=root, capture_output=True)
    save_state(root)
    save_left(root)
    assert stray(stopped) == {f"src/pkg/{name}"}


def test_neither_is_the_target_of_a_sealed_link(stopped: Project) -> None:
    """The input is a link: what it says is in a file of any other name."""
    root = stopped.root
    git(root, "merge", "--abort")
    git(root, "switch", "-q", "main")
    stopped.write("src/pkg/options.txt", "A := 1\n")
    (root / "src/pkg/rules.mk").symlink_to("options.txt")
    stopped.commit_all("sealed link")
    git(root, "push", "-q", "origin", "main")
    git(root, "switch", "-q", "feat/1.3-a")
    subprocess.run(["git", "merge", "--no-commit", "main"], cwd=root, capture_output=True)
    save_state(root)
    save_left(root)
    assert "src/pkg/options.txt" in stray(stopped)


def test_claude_does_not_write_that_file(stopped: Project) -> None:
    assert write(stopped, LEFT).returncode == BLOCKED
    for cmd in (f"echo x > {LEFT}", f"rm {LEFT}", f"cp /tmp/x {LEFT}", f"sed -i s/a/b/ {LEFT}"):
        assert bash(stopped, cmd).returncode == BLOCKED, cmd
    refused(stopped.run("guard_bash.sh", bash_payload(f"mv docs/x {LEFT}")), "BLOCKED")
