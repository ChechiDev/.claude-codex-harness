"""I8 knows the commit of the ledger (parallel design, §5): the one that
`_parallel_ledger.commit` makes when a line enters a pair. Any other commit still warns."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import _guard
import _parallel_ledger as ledger
import pytest
from _parallel_ledger import Record
from test_parallel_pair import git, save

OLD = "11111111-1111-1111-1111-111111111111"
NEW = "22222222-2222-2222-2222-222222222222"
FIRST = Record("1.3", "1.5", "feat/1.3-x", OLD, ("1.4",))
SUBJECT = "chore(parallel): pair 1.3 with 1.5"


@pytest.fixture(params=["", "app/"], ids=["root", "subfolder"])
def repo(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git(tmp_path, "init", "-q", "-b", "main")
    root = tmp_path / str(request.param)
    (root / "progress").mkdir(parents=True)
    (root / "feature_list.json").write_text('{"features": []}')
    save(tmp_path, "init")
    git(tmp_path, "switch", "-q", "-c", "feat/1.3-x")
    monkeypatch.setattr(_guard, "ROOT", root)
    monkeypatch.chdir(root)
    return root


def put(root: Path, *records: Record) -> None:
    (root / ledger.PATH).write_text(ledger.render(records))


def test_the_commit_of_the_ledger_is_not_stray(repo: Path) -> None:
    assert ledger.commit(FIRST)
    assert _guard.stray_commits() == []
    assert ledger.commit(Record("1.3", "1.6", "feat/1.3-x", NEW, ()))  # a later attempt
    assert _guard.stray_commits() == []


def more_files(root: Path) -> None:
    put(root, FIRST)
    (root / "extra.py").write_text("x = 1\n")


def unreadable(root: Path) -> None:
    (root / ledger.PATH).write_text("{}\n")


def another_line(root: Path) -> None:
    put(root, Record("1.5", "1.3", "feat/1.5-x", OLD, ()))


def another_partner(root: Path) -> None:
    put(root, Record("1.3", "1.6", "feat/1.3-x", OLD, ()))


def one_more_record(root: Path) -> None:
    put(root, FIRST, Record("2.1", "2.2", "feat/2.1-x", NEW, ()))


def a_link(root: Path) -> None:
    (root / "elsewhere.json").write_text(ledger.render([FIRST]))
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    git(root, "branch", "-f", "main")
    (root / ledger.PATH).symlink_to("../elsewhere.json")


@pytest.mark.parametrize(
    "change", [more_files, unreadable, another_line, another_partner, one_more_record, a_link]
)
def test_any_other_change_with_that_subject_is_stray(
    repo: Path, change: Callable[[Path], None]
) -> None:
    change(repo)
    save(repo, SUBJECT)
    assert len(_guard.stray_commits()) == 1


@pytest.mark.parametrize("subject", ["chore: pair", f"{SUBJECT} now", SUBJECT.replace("1.5", "x")])
def test_the_ledger_with_another_subject_is_stray(repo: Path, subject: str) -> None:
    put(repo, FIRST)
    save(repo, subject)
    assert len(_guard.stray_commits()) == 1


def test_a_ledger_written_in_another_way_is_stray(repo: Path) -> None:
    """The same record twice: the ledger never writes that."""
    ledger.commit(FIRST)
    path = repo / ledger.PATH
    data = json.loads(path.read_text())
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({**data, "records": data["records"] * 2}, indent=2) + "\n")
    save(repo, SUBJECT)
    assert len(_guard.stray_commits()) == 1


def test_a_change_of_the_same_attempt_is_stray(repo: Path) -> None:
    """The ledger never writes an attempt twice."""
    ledger.commit(FIRST)
    put(repo, Record("1.3", "1.5", "feat/1.3-other", OLD, ()))
    save(repo, SUBJECT)
    assert len(_guard.stray_commits()) == 1


def test_a_commit_that_drops_a_record_is_stray(repo: Path) -> None:
    ledger.commit(Record("2.1", "2.2", "feat/2.1-x", NEW, ()))
    put(repo, FIRST)
    save(repo, SUBJECT)
    assert len(_guard.stray_commits()) == 1
