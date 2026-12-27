"""I8 knows the commit of a task close (step 8c): exactly its three files, approved and with
their receipt. Every other commit outside the harness close still warns."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

import _guard
import _harness
import _verdict
import pytest
from test_parallel_pair import git, save

VERDICT = "progress/task_close_1.3.md"
RECEIPT = "progress/verdict_task_close_1.3.md.sha256"
HISTORY = "progress/review_history/1.3.md"
SUBJECT = "chore(parallel): close task 1.3 [1.3]"


@pytest.fixture(params=["", "app/"], ids=["root", "subfolder"])
def repo(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project on a task branch, alone in its repository or inside a bigger one."""
    git(tmp_path, "init", "-q", "-b", "main")
    root = tmp_path / str(request.param)
    root.mkdir(exist_ok=True)
    (root / "feature_list.json").write_text('{"features": []}')
    save(tmp_path, "init")
    git(tmp_path, "switch", "-q", "-c", "feat/1.3-x")
    monkeypatch.setattr(_guard, "ROOT", root)
    monkeypatch.chdir(root)
    return root


MATRIX = "\n## Traceability\n\n| Point | Test | Status |\n|---|---|---|\n| goal | t.py | met |\n"


def close(
    root: Path, verdict: str = "TASK_CLOSE_APPROVED", tid: str = "1.3", matrix: str = MATRIX
) -> None:
    data = f"**Verdict:** {verdict}\n{matrix}".encode()
    rel = f"progress/task_close_{tid}.md"
    (root / "progress/review_history").mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(data)
    line = _verdict.receipt_line(hashlib.sha256(data).hexdigest(), rel, "task-close")
    (root / _verdict.receipt_rel(rel)).write_bytes(line)
    (root / f"progress/review_history/{tid}.md").write_text(
        f"# Review history\n\n## Round 1: task-close gate, {verdict} (2026-12-21 10:00)\n\n"
        + data.decode().strip().replace("## ", "#### ")
        + "\n"
    )


def test_the_commit_of_a_task_close_is_not_stray(repo: Path) -> None:
    close(repo)
    save(repo, SUBJECT)
    assert _harness.read_verdict(repo / VERDICT) == "TASK_CLOSE_APPROVED"
    assert _guard.stray_commits() == []


def one_more(root: Path) -> None:
    (root / "extra.py").write_text("x = 1\n")


def outside(root: Path) -> None:
    (root / "progress/current.md").write_text("x\n")


def no_matrix(root: Path) -> None:
    close(root, matrix="")


def gap(root: Path) -> None:
    close(root, matrix=MATRIX.replace("met", "gap"))


def one_less(root: Path) -> None:
    (root / HISTORY).unlink()


def bad_receipt(root: Path) -> None:
    (root / RECEIPT).write_text("0\n")


def no_round(root: Path) -> None:
    (root / HISTORY).write_text("# Review history\n")


def only_the_heading(root: Path) -> None:
    kept = (root / HISTORY).read_text()
    (root / HISTORY).write_text(kept.partition("\n\n**Verdict:**")[0] + "\n")


def last_round_rejected(root: Path) -> None:
    with (root / HISTORY).open("a") as out:
        out.write("\n## Round 2: task-close gate, CHANGES_REQUESTED (2026-12-21 11:00)\n")


def rejected(root: Path) -> None:
    close(root, "CHANGES_REQUESTED")


def linked(root: Path) -> None:
    (root / HISTORY).unlink()
    (root / HISTORY).symlink_to("/etc/passwd")


def other_task(root: Path) -> None:
    for rel in (VERDICT, RECEIPT, HISTORY):
        (root / rel).unlink()
    close(root, tid="1.5")


@pytest.mark.parametrize(
    "spoil",
    [
        one_more,
        outside,
        one_less,
        bad_receipt,
        no_matrix,
        gap,
        no_round,
        only_the_heading,
        last_round_rejected,
        rejected,
        linked,
        other_task,
    ],
)
def test_anything_else_under_its_subject_still_warns(
    repo: Path, spoil: Callable[[Path], None]
) -> None:
    close(repo)
    spoil(repo)
    save(repo, SUBJECT)
    assert len(_guard.stray_commits()) == 1


def test_a_replacement_with_another_parent_does_not_hide_it_either(repo: Path) -> None:
    """The replacement says that the extra file was in its parent."""
    before = git(repo, "rev-parse", "HEAD")
    close(repo)
    one_more(repo)
    save(repo, SUBJECT)
    made = git(repo, "rev-parse", "HEAD")
    git(repo, "reset", "-q", "--hard", before)
    one_more(repo)
    save(repo, "wip")
    fake = git(repo, "commit-tree", f"{made}^{{tree}}", "-p", "HEAD", "-m", SUBJECT)
    git(repo, "reset", "-q", "--hard", made)
    git(repo, "replace", made, fake)
    assert [line for line in _guard.stray_commits() if "close task" in line]


def test_a_replacement_does_not_hide_what_the_commit_has(repo: Path) -> None:
    close(repo)
    save(repo, SUBJECT)
    clean = git(repo, "rev-parse", "HEAD")
    one_more(repo)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--amend", "--no-edit")
    git(repo, "replace", "HEAD", clean)
    assert len(_guard.stray_commits()) == 1


@pytest.mark.parametrize(
    "subject",
    [
        "wip by hand",
        "wip [1.3]",
        "chore(parallel): close task 1.5 [1.3]",
        "chore: close task 1.3",
        f"{SUBJECT} more",
        "chore: x [1.3.1]",
        "x [ISS-1.3]",
    ],
)
def test_the_three_files_under_another_subject_still_warn(repo: Path, subject: str) -> None:
    close(repo)
    save(repo, subject)
    assert len(_guard.stray_commits()) == 1


def test_deleting_the_three_files_still_warns(repo: Path) -> None:
    close(repo)
    save(repo, SUBJECT)
    for rel in (VERDICT, RECEIPT, HISTORY):
        (repo / rel).unlink()
    save(repo, SUBJECT)
    assert len(_guard.stray_commits()) == 1


def test_a_merge_with_that_subject_still_warns(repo: Path) -> None:
    git(repo, "switch", "-q", "-c", "side")
    close(repo)
    save(repo, SUBJECT)
    git(repo, "switch", "-q", "feat/1.3-x")
    who = ("-c", "user.name=x", "-c", "user.email=x@x")
    git(repo, *who, "merge", "-q", "--no-ff", "-m", SUBJECT, "side")
    assert len(_guard.stray_commits()) == 1
