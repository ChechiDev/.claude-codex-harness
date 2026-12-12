"""Issue #134: the implementer deletes the files its subtask declares in `files:`.

While the subtask is in progress with its plan approved, `rm` and `git rm` pass on
exactly the declared paths (no globs, no recursive or directory deletions, no links,
nothing else), and `rmdir` removes a directory those deletions leave empty.
"""

from __future__ import annotations

import os
import subprocess

import pytest
from conftest import DECLARED, Project, bash_payload

BLOCKED = 2
OLD = "src/pkg/domain/old.py"
OTHER = "src/pkg/other.py"
FILES = [DECLARED, OLD]


@pytest.fixture
def proj(project: Project) -> Project:
    project.write(OLD, "x = 1\n")
    project.write(OTHER, "y = 1\n")
    project.set_leaf(files=FILES)
    project.commit_all("files")
    return project


def _rc(project: Project, cmd: str) -> subprocess.CompletedProcess[str]:
    return project.run("guard_bash.sh", bash_payload(cmd))


@pytest.mark.parametrize(
    "cmd",
    [
        f"rm {DECLARED}",
        f"rm -f {DECLARED}",
        f"rm -fv -- {DECLARED}",
        f"rm --force {DECLARED} {OLD}",
        f"rm ./{DECLARED}",
        f"git rm {DECLARED}",
        f"git rm -q -f -- {DECLARED} {OLD}",
        f"git rm --quiet --force {OLD}",
        f"bash -c 'rm {OLD}'",
        f"rm {DECLARED} && rmdir src/pkg/domain",
        "rmdir src/pkg/domain",
        "rmdir -v src/pkg/domain src/pkg",
        "rmdir --ignore-fail-on-non-empty src/pkg/domain",
    ],
)
def test_declared_deletions_pass(proj: Project, cmd: str) -> None:
    res = _rc(proj, cmd)
    assert res.returncode == 0, (cmd, res.stderr)


def test_absolute_spelling_passes(proj: Project) -> None:
    res = _rc(proj, f"rm {proj.root / DECLARED}")
    assert res.returncode == 0, res.stderr


def test_missing_declared_file_passes(proj: Project) -> None:
    (proj.root / OLD).unlink()
    res = _rc(proj, f"rm -f {OLD}")
    assert res.returncode == 0, res.stderr


@pytest.mark.parametrize(
    "cmd",
    [
        f"rm {OTHER}",
        f"rm {DECLARED} {OTHER}",
        f"git rm {OTHER}",
        "rm src/pkg/domain/*.py",
        "rm src/pkg/domain/user.p?",
        "rm src/pkg/domain/[u]ser.py",
        "git rm 'src/pkg/domain/*.py'",
        f"git rm ':(glob){DECLARED}'",
        f"git rm ':/{DECLARED}'",
        f"rm -r {DECLARED}",
        f"rm -rf {DECLARED}",
        f"rm -R {DECLARED}",
        f"rm --recursive {DECLARED}",
        f"rm -d {DECLARED}",
        f"rm -i {DECLARED}",
        f"git rm -r {DECLARED}",
        f"git rm -rf {DECLARED}",
        f"git rm --cached {DECLARED}",
        f"git -C . rm {DECLARED}",
        f"git -c core.ignorecase=true rm {DECLARED}",
        f"git --icase-pathspecs rm {DECLARED}",
        f"GIT_ICASE_PATHSPECS=1 git rm {DECLARED}",
        f"unlink {DECLARED}",
        f"shred -u {DECLARED}",
        f"mv {DECLARED} /tmp/",
        "find src -name user.py -delete",
        f"echo {DECLARED} | xargs rm",
        f"echo {OTHER} | xargs git rm",
        f"rm $(echo {DECLARED})",
        "rm -rf src/pkg/domain",
        "rmdir -p src/pkg/domain",
        "rmdir --parents src/pkg/domain",
        "rmdir src",
        "rmdir src/pkg/infra",
    ],
)
def test_everything_else_stays_blocked(proj: Project, cmd: str) -> None:
    (proj.root / "src/pkg/infra").mkdir(parents=True, exist_ok=True)
    res = _rc(proj, cmd)
    assert res.returncode == BLOCKED, (cmd, res.stderr)


def test_pathspec_from_file_is_blocked(proj: Project) -> None:
    proj.write("list.txt", f"{OTHER}\n")
    for sub in ("rm", "checkout", "restore"):
        res = _rc(proj, f"git {sub} --pathspec-from-file=list.txt")
        assert res.returncode == BLOCKED, (sub, res.stderr)


def test_declared_directory_is_not_deleted(proj: Project) -> None:
    proj.set_leaf(files=[DECLARED, "src/pkg/domain"])
    for cmd in ("rm src/pkg/domain", "rm -d src/pkg/domain", "git rm src/pkg/domain"):
        res = _rc(proj, cmd)
        assert res.returncode == BLOCKED, (cmd, res.stderr)


def test_declared_symlink_is_not_deleted(proj: Project) -> None:
    link = "src/pkg/domain/link.py"
    os.symlink("user.py", proj.root / link)
    proj.set_leaf(files=[DECLARED, link])
    for cmd in (f"rm {link}", f"git rm {link}"):
        res = _rc(proj, cmd)
        assert res.returncode == BLOCKED, (cmd, res.stderr)


def test_declared_file_through_a_linked_dir_is_not_deleted(proj: Project) -> None:
    os.symlink("domain", proj.root / "src/pkg/alias")
    res = _rc(proj, "rm src/pkg/alias/user.py")
    assert res.returncode == BLOCKED, res.stderr
    proj.set_leaf(files=[DECLARED, "src/pkg/alias/user.py"])
    res = _rc(proj, "rm src/pkg/alias/user.py")
    assert res.returncode == BLOCKED, res.stderr


def test_declared_acceptance_test_is_never_deleted(proj: Project) -> None:
    acc = "tests/acceptance/test_1.1.1.py"
    proj.write(acc, "def test_x(): pass\n")
    proj.set_leaf(files=[DECLARED, acc])
    for cmd in (f"rm {acc}", f"git rm {acc}"):
        res = _rc(proj, cmd)
        assert res.returncode == BLOCKED, (cmd, res.stderr)


@pytest.mark.parametrize("status", ["pending", "done"])
def test_needs_the_subtask_in_progress(proj: Project, status: str) -> None:
    proj.set_leaf(status=status, files=FILES)
    for cmd in (f"rm {DECLARED}", f"git rm {DECLARED}", "rmdir src/pkg/domain"):
        res = _rc(proj, cmd)
        assert res.returncode == BLOCKED, (status, cmd, res.stderr)


def test_needs_the_plan_approved(proj: Project) -> None:
    proj.set_verdict("plan", "CHANGES_REQUESTED", "PLAN_APPROVED is not given")
    for cmd in (f"rm {DECLARED}", f"git rm {DECLARED}", "rmdir src/pkg/domain"):
        res = _rc(proj, cmd)
        assert res.returncode == BLOCKED, (cmd, res.stderr)


def test_the_block_names_the_supported_way(proj: Project) -> None:
    res = _rc(proj, f"rm -rf {DECLARED}")
    assert res.returncode == BLOCKED
    assert "rm <path>" in res.stderr


@pytest.mark.parametrize(
    "cmd",
    [
        # a `cd` the shell may skip: the guard cannot know where a relative path lands
        "cd src/pkg; false && cd domain; rm user.py",
        "cd src/pkg/domain && rm user.py",
        "pushd src/pkg/domain && rm user.py",
        # brace expansion is the shell's, not a literal name
        "rm src/pkg/domain/{user,old}.py",
        "rm src/pkg/domain/user.p{y,}",
        # a wrapper's environment reaches git
        f"env GIT_ICASE_PATHSPECS=1 git rm {DECLARED}",
        f"command git rm {DECLARED}",
        # an explicit operand of the command find / xargs run
        f"find /dev/null -exec rm {OTHER} ';'",
        f"find /dev/null -exec rm {DECLARED} ';'",
        f"echo x | xargs rm {DECLARED}",
    ],
)
def test_review_findings_stay_blocked(proj: Project, cmd: str) -> None:
    res = _rc(proj, cmd)
    assert res.returncode == BLOCKED, (cmd, res.stderr)


def test_brace_names_declared_literally_are_not_deleted(proj: Project) -> None:
    proj.set_leaf(files=[DECLARED, "src/pkg/{user,other}.py"])
    res = _rc(proj, "rm 'src/pkg/{user,other}.py'")
    assert res.returncode == BLOCKED, res.stderr


@pytest.mark.parametrize(
    "cmd",
    [
        # a variable's value: Bash may have skipped the assignment
        f'P={OTHER}; false && P={DECLARED}; rm "$P"',
        f"P={DECLARED}; rm $P",
        # a git environment reaching a nested shell
        f"env GIT_ICASE_PATHSPECS=1 bash -c 'git rm -f {DECLARED}'",
        f"git --icase-pathspecs rm -f {DECLARED}",
        "git rm -f --pathspec-from-f=paths.txt",
        "git rm -f --pathspec-fr=paths.txt",
        # `..` through a link
        "rm src/pkg/link/../domain/user.py",
    ],
)
def test_review_round_2_stays_blocked(proj: Project, cmd: str) -> None:
    os.symlink("domain", proj.root / "src/pkg/link")
    res = _rc(proj, cmd)
    assert res.returncode == BLOCKED, (cmd, res.stderr)


def test_a_substitution_does_not_reset_what_the_guard_knows(proj: Project) -> None:
    cmd = f'P={OTHER}; false && P={DECLARED}; rm "$P" < "$(printf /dev/null)"'
    res = _rc(proj, cmd)
    assert res.returncode == BLOCKED, res.stderr
