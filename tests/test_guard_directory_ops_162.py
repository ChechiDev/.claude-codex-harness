"""Issue #162: an operation on a protected state directory as a whole (remove,
replace, move, a recursive copy that writes a tree into it) is blocked like the
same operation on the files inside it."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from conftest import Project, bash_payload

BLOCKED = 2
STATE_DIRS = ("progress/review_history", "progress/oracle_migrations", "progress/project_items")


@pytest.fixture
def proj(project: Project, tmp_path: Path) -> Project:
    for rel in STATE_DIRS:
        project.write(f"{rel}/1.1.1.md", "x\n")
    (tmp_path / "fake").mkdir()
    (tmp_path / "fake" / "1.1.1.md").write_text("forged\n", encoding="utf-8")
    (tmp_path / "empty").mkdir()
    for tree in ("progress", "tests/acceptance"):
        (tmp_path / "tree" / tree).mkdir(parents=True)
    (tmp_path / "tree" / "progress" / "plan_review_1.1.1.md").write_text("x\n", encoding="utf-8")
    project.env["TMPD"] = str(tmp_path)
    return project


def _run(project: Project, cmd: str) -> subprocess.CompletedProcess[str]:
    tmp = project.env["TMPD"]
    return project.run("guard_bash.sh", bash_payload(cmd.replace("@T", tmp)))


DIR_OPS = (
    "rm -rf {d}",
    "rm -r {d}/",
    "rmdir {d}",
    "mv {d} @T/moved",
    "mv @T/fake {d}",
    "mv -T @T/fake {d}",
    "cp -r @T/fake {d}",
    "cp -rT @T/fake {d}",
    "cp -a @T/fake/. {d}/",
    "rsync -a --delete @T/empty/ {d}/",
    "rsync -a @T/fake/ {d}",
    "ln -sfn @T/fake {d}",
    "git rm -r -q {d}",
    "git clean -fdx {d}",
    "find {d} -delete",
    "find {d} -type f -exec rm {{}} +",
    "install -d {d}",
)


@pytest.mark.parametrize("op", DIR_OPS)
@pytest.mark.parametrize("d", STATE_DIRS)
def test_operations_on_a_protected_progress_dir_are_blocked(proj: Project, d: str, op: str) -> None:
    res = _run(proj, op.format(d=d))
    assert res.returncode == BLOCKED, (op.format(d=d), res.stderr)


@pytest.mark.parametrize(
    "cmd",
    [
        "cp -r @T/tree/progress .",
        "cp -R @T/tree/progress ./",
        "cp -rT @T/fake progress",
        "cp -a @T/fake/. progress/",
        "rsync -a @T/fake/ progress/",
        "rsync -a --delete @T/empty/ progress/",
        "cp -r @T/tree/tests .",
        "cp -r @T/tree/tests/acceptance tests/",
        "rsync -a @T/tree/ .harness/",
        "cp -r @T/fake .harness",
        "rsync -a @T/fake/ .git/",
        "cp -r @T/fake .git/harness-verdict-slot",
    ],
)
def test_recursive_copies_into_protected_trees_are_blocked(proj: Project, cmd: str) -> None:
    res = _run(proj, cmd)
    assert res.returncode == BLOCKED, (cmd, res.stderr)


@pytest.mark.parametrize(
    "cmd",
    [
        'rm -rf "$D/progress"',
        "rm -rf $D/progress/review_history",
        "rm -rf ${D}/oracle_migrations",
        "rm -rf $D/project_items/",
        "rm -rf $D/tests",
        "rm -rf $D/.harness",
        "mv $D/review_history /tmp/x",
        "cp -r @T/fake $D/review_history",
        "cd $D && rm -rf progress",
        "cd $D && rm -rf review_history",
    ],
)
def test_unresolved_spellings_of_a_protected_dir_are_blocked(proj: Project, cmd: str) -> None:
    res = _run(proj, cmd)
    assert res.returncode == BLOCKED, (cmd, res.stderr)


@pytest.mark.parametrize(
    "cmd",
    [
        "cp -r @T/fake build/",
        "cp -r @T/fake build",
        "rsync -a @T/fake/ build/",
        "cp -r @T/fake docs/",
        "cp -r @T/fake progress/notes",
        "cp @T/fake/1.1.1.md progress/notes.md",
        "mkdir -p build/x",
        "rm -rf build",
        "rm -rf $D/build",
        "cd $D && rm -rf build",
        "cp -r docs docs-copy",
        "ls progress/review_history",
        "cat progress/review_history/1.1.1.md",
        "cp -r progress/review_history @T/backup",
        "rsync -a progress/ @T/backup/",
    ],
)
def test_other_directory_operations_still_pass(proj: Project, cmd: str) -> None:
    (proj.root / "build").mkdir(exist_ok=True)
    (proj.root / "docs").mkdir(exist_ok=True)
    res = _run(proj, cmd)
    assert res.returncode == 0, (cmd, res.stderr)


@pytest.mark.parametrize(
    "cmd",
    [
        "cp -ST @T/fake/1.1.1.md progress/review_history/",
        "cp -S .bak -T @T/fake progress/review_history",
        "cp -tprogress @T/tree/progress/plan_review_1.1.1.md",
        "cp -rtprogress @T/tree/progress/plan_review_1.1.1.md",
        "cp -rt progress/review_history @T/fake",
        "cp --target=progress/review_history @T/fake/1.1.1.md",
        "cp --rec -T @T/fake progress",
        "cp --no-target -r @T/fake progress",
        "ln -sfnT @T/fake progress/review_history",
        "rm -rf ${D}/progre*",
        "rm -rf $D/progress/review_his*",
        "rm -rf $(dirname $(pwd))/progress",
        'rm "$D/docs/plan/PLAN.md"',
        "rm $D/progress/review_history/1.1.1.md",
        "git -C docs clean -fd -- plan",
        "git -C src/pkg checkout -- domain/user.py",
        "git --work-tree=. clean -fd -- progress",
    ],
)
def test_review_findings_are_blocked(proj: Project, cmd: str) -> None:
    proj.write("docs/plan/PLAN.md", "# Plan\n")
    res = _run(proj, cmd)
    assert res.returncode == BLOCKED, (cmd, res.stderr)


def test_a_link_entry_in_a_protected_dir_is_protected(proj: Project, tmp_path: Path) -> None:
    target = tmp_path / "outside.md"
    target.write_text("x\n", encoding="utf-8")
    entry = proj.root / "progress/plan_review_9.9.9.md"
    entry.symlink_to(target)
    for cmd in ("rm progress/plan_review_9.9.9.md", "mv progress/plan_review_9.9.9.md /tmp/"):
        res = _run(proj, cmd)
        assert res.returncode == BLOCKED, (cmd, res.stderr)


@pytest.mark.parametrize(
    "cmd",
    [
        "rm $D/tests/unit/test_x.py",
        "rm $D/progress/current.md",
        "cp -S .bak @T/fake/1.1.1.md build/",
        "git -C docs status",
    ],
)
def test_review_fixes_keep_these_open(proj: Project, cmd: str) -> None:
    (proj.root / "build").mkdir(exist_ok=True)
    (proj.root / "docs").mkdir(exist_ok=True)
    res = _run(proj, cmd)
    assert res.returncode == 0, (cmd, res.stderr)


@pytest.mark.parametrize(
    "cmd",
    [
        "rsync -a --delete @T/empty/ progress/ -B 4096",
        "rsync -a --delete @T/empty/ progress/review_history/ --exclude x",
        "rm -rf progress/review_{history,old}",
        "rm -rf {progress,x}",
        "rm -rf progress/review_hist{o..o}ry",
        "printf '%s\\n' history | xargs -I{} rm -rf 'progress/review_{}'",
        "printf '%s\\n' history | xargs -I X rm -rf progress/review_X",
        'cp -r "$S" .',
        "ln -sfT @T/fake progress/review_history",
        "ln -sf @T/fake/1.1.1.md progress/plan_review_1.1.1.md",
    ],
)
def test_review_round_2_is_blocked(proj: Project, cmd: str) -> None:
    res = _run(proj, cmd)
    assert res.returncode == BLOCKED, (cmd, res.stderr)


@pytest.mark.parametrize(
    "cmd",
    [
        "rsync -a -B 4096 @T/fake/ build/",
        'cp -r "$S" build/',
        "ln -s @T/fake build/link",
        "rm -rf build/{a,b}",
    ],
)
def test_review_round_2_keeps_these_open(proj: Project, cmd: str) -> None:
    (proj.root / "build").mkdir(exist_ok=True)
    res = _run(proj, cmd)
    assert res.returncode == 0, (cmd, res.stderr)


@pytest.mark.parametrize(
    "cmd",
    [
        "mv -tprogress/review_history @T/fake/1.1.1.md",
        "mv --target-directory=progress/review_history @T/fake/1.1.1.md",
        'rm -rf "$D"/{progress,build}',
        "git checkout HEAD 'progress/review_history/*.md'",
        "git checkout HEAD 'src/pkg/*.py'",
        'rsync -ab --backup-dir="$PWD/progress/review_history" @T/fake/ build/',
        "rsync -a --partial-dir=progress/review_history @T/fake/ build/",
        "rsync -a -Tprogress/review_history @T/fake/ build/",
        "cp -b @T/fake/1.1.1.md progress/plan_review_1.1.1.md",
    ],
)
def test_review_round_3_is_blocked(proj: Project, cmd: str) -> None:
    (proj.root / "build").mkdir(exist_ok=True)
    res = _run(proj, cmd)
    assert res.returncode == BLOCKED, (cmd, res.stderr)
