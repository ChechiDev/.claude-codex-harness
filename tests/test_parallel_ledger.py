"""The versioned ledger of the pairs, `progress/parallel.json` (step 7b of the parallel
design): each line commits its own record, alone, in its own branch.
"""

from __future__ import annotations

import contextlib
import json
import subprocess
from dataclasses import replace
from pathlib import Path

import _parallel_ledger as ledger
import pytest
from _parallel_ledger import LedgerError, Record
from conftest import TOOLKIT

ONE = Record("1.3", "1.5", "feat/1.3-x", "11111111-1111-4111-8111-111111111111", ("1.4",))
TWO = Record("1.5", "1.3", "feat/1.5-x", "22222222-2222-4222-8222-222222222222", ("1.4",))


def git(repo: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=repo, text=True, capture_output=True, check=False)
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


@pytest.fixture(params=[".", "sub dir"])
def project(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """The project is the repository, or a directory of it."""
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "ana")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "ana@x")
    root = tmp_path / str(request.param)
    (root / "progress").mkdir(parents=True)
    git(tmp_path, "init", "-q", "-b", "main")
    (root / "code.py").write_text("a = 1\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "start")
    return root


def commit(project: Path, record: Record) -> bool:
    with contextlib.chdir(project):
        return ledger.commit(record)


def test_a_record_survives_the_file(project: Path) -> None:
    assert commit(project, ONE) is True
    text = (project / ledger.PATH).read_text()
    assert ledger.parse(text) == (ONE,)
    assert json.loads(text) == {
        "v": 1,
        "records": [
            {
                "line": "1.3",
                "other": "1.5",
                "branch": "feat/1.3-x",
                "attempt": ONE.attempt,
                "skipped": ["1.4"],
            }
        ],
    }


def test_the_commit_has_the_ledger_and_nothing_else(project: Path) -> None:
    (project / "code.py").write_text("a = 2\n")
    (project / "staged.py").write_text("b = 1\n")
    (project / "untracked.py").write_text("c = 1\n")
    git(project, "add", "staged.py")
    commit(project, ONE)
    files = git(project, "show", "--relative", "--name-only", "--format=", "HEAD")
    assert files == "progress/parallel.json"
    status = git(project, "status", "--porcelain", ".")
    assert [line[:2].strip() for line in status.splitlines()] == ["M", "A", "??"]
    message = git(project, "log", "-1", "--format=%B")
    assert message == "chore(parallel): pair 1.3 with 1.5"


def test_the_same_attempt_is_committed_once(project: Path) -> None:
    commit(project, ONE)
    head = git(project, "rev-parse", "HEAD")
    assert commit(project, replace(ONE, skipped=())) is False  # what was skipped then stays
    assert git(project, "rev-parse", "HEAD") == head
    assert ledger.parse((project / ledger.PATH).read_text()) == (ONE,)


def test_a_new_attempt_replaces_the_record_of_its_line_only(project: Path) -> None:
    commit(project, TWO)
    commit(project, ONE)
    again = replace(ONE, attempt="33333333-3333-4333-8333-333333333333")
    commit(project, again)
    assert ledger.parse((project / ledger.PATH).read_text()) == (again, TWO)


@pytest.mark.parametrize("staged", [False, True])
def test_a_crash_before_the_commit_is_finished_by_the_retry(project: Path, staged: bool) -> None:
    (project / ledger.PATH).write_text(ledger.render([ONE]))
    if staged:
        git(project, "add", "-A")
    assert commit(project, ONE) is True
    assert git(project, "status", "--porcelain") == ""


def test_a_record_that_is_only_staged_is_not_lost(project: Path) -> None:
    (project / ledger.PATH).write_text(ledger.render([TWO]))
    git(project, "add", "-A")
    (project / ledger.PATH).unlink()
    commit(project, ONE)
    assert ledger.parse((project / ledger.PATH).read_text()) == (ONE, TWO)
    assert git(project, "status", "--porcelain") == ""


def test_a_refused_commit_is_an_error_and_the_retry_works(project: Path) -> None:
    top = Path(git(project, "rev-parse", "--show-toplevel"))
    hook = top / ".git/hooks/pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho 'no commits today' >&2\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(LedgerError, match="no commits today"):
        commit(project, ONE)
    hook.unlink()
    assert commit(project, ONE) is True
    assert git(project, "status", "--porcelain") == ""


BAD = {
    "no json": "{",
    "a list": "[]",
    "another version": '{"v": 2, "records": []}',
    "no records": '{"v": 1}',
    "unknown field": '{"v": 1, "records": [], "x": 1}',
    "a record that is no object": '{"v": 1, "records": [1]}',
    "conflict markers": "<<<<<<< HEAD\n{}\n=======\n{}\n>>>>>>> x\n",
    "a bad line": ledger.render([replace(ONE, line="x")]),
    "a bad other": ledger.render([replace(ONE, other="../1")]),
    "a bad branch": ledger.render([replace(ONE, branch="--force")]),
    "a bad attempt": ledger.render([replace(ONE, attempt="x")]),
    "a bad skipped": ledger.render([replace(ONE, skipped=("ISS-1",))]),
    "a line with itself": ledger.render([replace(ONE, other="1.3")]),
}


@pytest.mark.parametrize("name", BAD)
def test_a_broken_ledger_is_an_error_and_is_left_as_it_is(project: Path, name: str) -> None:
    (project / ledger.PATH).write_text(BAD[name])
    head = git(project, "rev-parse", "HEAD")
    with pytest.raises(LedgerError, match=r"parallel\.json"):
        commit(project, ONE)
    assert (project / ledger.PATH).read_text() == BAD[name]
    assert git(project, "rev-parse", "HEAD") == head


def test_the_union_of_two_branches_has_every_record_once() -> None:
    base, ours, theirs = ledger.render([]), ledger.render([TWO, ONE]), ledger.render([TWO])
    assert ledger.parse(ledger.union(base, ours, theirs)) == (ONE, TWO)
    assert ledger.union(ours, theirs) == ledger.union(theirs, ours) == ledger.render([ONE, TWO])


def test_the_plan_rules_can_import_it() -> None:
    """Step 9 reads it from `_harness.validate`: it must not import `_harness` back."""
    res = subprocess.run(
        [
            "python3",
            "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); import _parallel_ledger; "
            "print(sorted(m for m in sys.modules if m in ('_harness', '_issue', '_parallel')))",
            str(TOOLKIT / "lib"),
        ],
        text=True,
        capture_output=True,
        check=True,
    )
    assert res.stdout.strip() == "[]"
