"""baseline-create on symlinked verification configs (issue #128).

`git hash-object` follows a symlink while `<commit>:<path>` is the blob of the link
itself, so every linked config read as drift. Both sides now follow the links: an
unchanged one is silent; a change of the target's content, of the link's target or of
the kind of file still warns, and so does a link the commit cannot resolve.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from conftest import Project
from test_verification_contract_66 import _py, _python_project, _warns

RUFF = "line-length = 100\n"
RUFF_LAX = "line-length = 200\n"
MYPY = "[mypy]\nstrict = True\n"
FLAKE8 = "[flake8]\nmax-line-length = 100\n"
CONFIGS = {"ruff.toml": RUFF, "mypy.ini": MYPY, ".flake8": FLAKE8}


def _link(project: Project, rel: str, target: str | Path) -> None:
    path = project.root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    path.symlink_to(target)


def _linked_ruff(project: Project) -> None:
    _python_project(project)
    project.write("cfg/ruff.toml.in", RUFF)
    _link(project, "ruff.toml", "cfg/ruff.toml.in")
    project.commit_all("pre-rule")


def _create(project: Project) -> list[str]:
    res = _py(project, "baseline-create", "--from", "HEAD")
    assert res.returncode == 0, res.stdout + res.stderr
    return _warns(res)


def _names(warns: list[str], rel: str) -> bool:
    return any(f"baseline-create: {rel} " in w for w in warns)


# ── unchanged: silent ────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", sorted(CONFIGS))
def test_an_unchanged_symlinked_config_is_silent(project: Project, name: str) -> None:
    _python_project(project)
    project.write("cfg/shared", CONFIGS[name])
    _link(project, name, "cfg/shared")
    _link(project, f"sub/{name}", "../cfg/shared")
    project.commit_all("pre-rule")
    assert _create(project) == []


def test_an_unchanged_symlinked_makefile_is_silent(project: Project) -> None:
    _python_project(project)
    (project.root / "Makefile").rename(project.root / "make.in")
    _link(project, "Makefile", "make.in")
    project.commit_all("pre-rule")
    assert _create(project) == []


def test_an_unchanged_chain_through_a_linked_directory_is_silent(project: Project) -> None:
    _python_project(project)
    project.write("cfg/v1/ruff.in", RUFF)
    _link(project, "cfg/current", "v1")
    _link(project, "cfg/ruff.link", "current/ruff.in")
    _link(project, "ruff.toml", "cfg/ruff.link")
    project.commit_all("pre-rule")
    assert _create(project) == []


def test_a_parent_step_after_a_linked_directory_is_silent(project: Project) -> None:
    _python_project(project)
    project.write("cfg/ruff.in", RUFF)
    project.write("cfg/v1/keep", "x\n")
    _link(project, "current", "cfg/v1")
    _link(project, "ruff.toml", "current/../ruff.in")  # cfg/ruff.in, not ./ruff.in
    project.commit_all("pre-rule")
    assert _create(project) == []


def test_a_parent_step_out_of_a_submodule_is_silent(project: Project) -> None:
    _python_project(project)
    project.write("lint.in", FLAKE8)
    project.write("vendor/keep", "x\n")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    for args in (["init", "-q"], ["add", "keep"], ["commit", "-q", "-m", "x"]):
        subprocess.run([*git, *args], cwd=project.root / "vendor", check=True)
    _link(project, ".flake8", "vendor/../lint.in")
    project.commit_all("pre-rule")
    assert _create(project) == []


# ── changed: still warns ─────────────────────────────────────────────────────


def test_a_changed_target_content_warns(project: Project) -> None:
    _linked_ruff(project)
    project.write("cfg/ruff.toml.in", RUFF_LAX)
    assert _names(_create(project), "ruff.toml")


def test_a_link_to_other_content_warns(project: Project) -> None:
    _python_project(project)
    project.write("cfg/strict", RUFF)
    project.write("cfg/lax", RUFF_LAX)
    _link(project, "ruff.toml", "cfg/strict")
    project.commit_all("pre-rule")
    _link(project, "ruff.toml", "cfg/lax")
    assert _names(_create(project), "ruff.toml")


def test_a_link_to_a_directory_warns(project: Project) -> None:
    _linked_ruff(project)
    _link(project, "ruff.toml", "cfg")
    assert _names(_create(project), "ruff.toml")


def test_a_link_to_another_file_with_the_same_content_warns(project: Project) -> None:
    _python_project(project)
    project.write("cfg/a", RUFF)
    project.write("cfg/b", RUFF)
    _link(project, "ruff.toml", "cfg/a")
    project.commit_all("pre-rule")
    _link(project, "ruff.toml", "cfg/b")
    assert _names(_create(project), "ruff.toml")


def test_another_route_to_the_same_file_warns(project: Project) -> None:
    _python_project(project)
    project.write("cfg/v1/ruff.in", RUFF)
    _link(project, "cfg/current", "v1")
    _link(project, "ruff.toml", "cfg/current/ruff.in")
    project.commit_all("pre-rule")
    _link(project, "ruff.toml", "cfg/v1/ruff.in")
    assert _names(_create(project), "ruff.toml")


def test_a_retargeted_directory_link_warns(project: Project) -> None:
    _python_project(project)
    project.write("cfg/v1/ruff.in", RUFF)
    project.write("cfg/v2/ruff.in", RUFF_LAX)
    _link(project, "cfg/current", "v1")
    _link(project, "ruff.toml", "cfg/current/ruff.in")
    project.commit_all("pre-rule")
    _link(project, "cfg/current", "v2")
    assert _names(_create(project), "ruff.toml")


def test_a_retargeted_directory_link_before_a_parent_step_warns(project: Project) -> None:
    _python_project(project)
    project.write("cfg/ruff.in", RUFF)
    project.write("cfg/v1/keep", "x\n")
    project.write("other/keep", "x\n")
    project.write("ruff.in", RUFF_LAX)
    _link(project, "current", "cfg/v1")
    _link(project, "ruff.toml", "current/../ruff.in")
    project.commit_all("pre-rule")
    _link(project, "current", "other")  # now reads ./ruff.in, tracked and unchanged
    assert _names(_create(project), "ruff.toml")


def test_a_directory_on_the_way_replaced_by_a_link_warns(project: Project) -> None:
    _python_project(project)
    project.write("ruff.in", RUFF)
    project.write("cfg/keep", "x\n")
    project.write("other/keep", "x\n")
    _link(project, "ruff.toml", "cfg/../ruff.in")
    project.commit_all("pre-rule")
    assert _create(project) == []
    (project.root / "cfg/keep").unlink()
    (project.root / "cfg").rmdir()
    _link(project, "cfg", "other")
    assert _names(_create(project), "ruff.toml")


def test_a_link_replaced_by_a_file_or_the_reverse_warns(project: Project) -> None:
    _linked_ruff(project)
    (project.root / "ruff.toml").unlink()
    project.write("ruff.toml", RUFF)
    assert _names(_create(project), "ruff.toml")
    project.commit_all("a regular file")
    assert _create(project) == []
    _link(project, "ruff.toml", "cfg/ruff.toml.in")
    assert _names(_create(project), "ruff.toml")


# ── what the commit cannot resolve: warns ────────────────────────────────────


def test_a_link_out_of_the_project_warns(project: Project) -> None:
    _python_project(project)
    outside = project.root.parent / f"{project.root.name}-ruff"
    outside.write_text(RUFF)
    _link(project, "ruff.toml", outside)
    _link(project, "sub/ruff.toml", os.path.join("..", "..", outside.name))
    project.commit_all("pre-rule")
    warns = _create(project)
    assert _names(warns, "ruff.toml"), warns
    assert _names(warns, "sub/ruff.toml"), warns


def test_a_link_to_an_untracked_file_warns(project: Project) -> None:
    _python_project(project)
    project.write(".gitignore", "local/\n")
    project.write("local/ruff.in", RUFF)
    _link(project, "ruff.toml", "local/ruff.in")
    project.commit_all("pre-rule")
    assert _names(_create(project), "ruff.toml")


def test_a_link_broken_after_the_commit_warns(project: Project) -> None:
    _python_project(project)
    project.write("cfg/flake8.in", FLAKE8)
    _link(project, ".flake8", "cfg/flake8.in")
    project.commit_all("pre-rule")
    (project.root / "cfg/flake8.in").unlink()
    assert _names(_create(project), ".flake8")
