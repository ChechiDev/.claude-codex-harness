"""Obsolete plan specs (decision 2026-12-12, with issue #134): `rm`, `mv` and `git rm`
on a file under docs/plan/ pass only for a subtask spec that is not in HEAD nor in the
index, is in no seal manifest and is not referenced by feature_list.json or the plan
files. Every other destructive operation on docs/plan/ (directories, globs, recursive,
links, other verbs) is blocked."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from conftest import Project, bash_payload

BLOCKED = 2
FOLDER = "docs/plan/phase-01-users"
OLD = f"{FOLDER}/1.1.9-old.md"
ISSUE_OLD = "docs/plan/issues/ISS-3-bug/ISS-3.9-old.md"


@pytest.fixture
def proj(project: Project) -> Project:
    project.write("docs/plan/PLAN.md", "# Plan\n")
    project.write("docs/plan/phase-01-users.md", "# Phase 01 — Users\n")
    project.write(f"{FOLDER}/1.1.1-user-entity.md", "# 1.1.1 User\n")
    project.commit_all("plan")
    project.write(OLD, "# 1.1.9 Old\n")
    project.write(ISSUE_OLD, "# ISS-3.9 Old\n")
    return project


def _run(project: Project, cmd: str) -> subprocess.CompletedProcess[str]:
    return project.run("guard_bash.sh", bash_payload(cmd))


@pytest.mark.parametrize(
    "cmd",
    [
        f"rm {OLD}",
        f"rm -f {OLD}",
        f"rm -v -- {OLD} {ISSUE_OLD}",
        f"git rm -q {OLD}",
        f"mv {OLD} /tmp/x.md",
        f"mv -f {OLD} {FOLDER}/1.1.8-old.md",
        f"echo x > {OLD}",
        f"cp {OLD} {FOLDER}/1.1.7-copy.md",
    ],
)
def test_an_obsolete_unversioned_spec_can_go(proj: Project, cmd: str) -> None:
    res = _run(proj, cmd)
    assert res.returncode == 0, (cmd, res.stderr)


def test_a_versioned_spec_is_kept(proj: Project) -> None:
    for cmd in (f"rm {FOLDER}/1.1.1-user-entity.md", f"git rm {FOLDER}/1.1.1-user-entity.md"):
        res = _run(proj, cmd)
        assert res.returncode == BLOCKED, (cmd, res.stderr)


def test_a_staged_spec_is_kept(proj: Project) -> None:
    subprocess.run(["git", "add", OLD], cwd=proj.root, check=True)
    for cmd in (f"rm {OLD}", f"git rm -f {OLD}", f"mv {OLD} /tmp/x.md"):
        res = _run(proj, cmd)
        assert res.returncode == BLOCKED, (cmd, res.stderr)


@pytest.mark.parametrize(
    "seal", ["progress/plan_task_1.1.sha256", "progress/plan_issue_ISS-3.sha256"]
)
def test_a_sealed_spec_is_kept(proj: Project, seal: str) -> None:
    proj.write(seal, f"{'0' * 64}  {OLD}\n{'0' * 64}  {ISSUE_OLD}\n")
    for target in (OLD, ISSUE_OLD):
        res = _run(proj, f"rm {target}")
        assert res.returncode == BLOCKED, (target, res.stderr)


INDEX = "<!-- plan:index:start -->\n{body}\n<!-- plan:index:end -->\n"


def test_the_working_derived_plan_does_not_keep_a_spec(proj: Project) -> None:
    """Decision 2026-12-12 (option 1): `make plan` derives feature_list.json and the
    PLAN.md index from every spec on disk, so their working copies do not count."""
    text = (proj.root / "feature_list.json").read_text(encoding="utf-8")
    proj.write("feature_list.json", text.replace("1.1.1-user-entity.md", "1.1.9-old.md"))
    link = "- [1.1.9](phase-01-users/1.1.9-old.md)"
    proj.write("docs/plan/PLAN.md", "# Plan\n\n" + INDEX.format(body=link))
    res = _run(proj, f"rm {OLD}")
    assert res.returncode == 0, res.stderr


def test_the_versioned_plan_keeps_a_spec(proj: Project) -> None:
    text = (proj.root / "feature_list.json").read_text(encoding="utf-8")
    proj.write("feature_list.json", text.replace("1.1.1-user-entity.md", "1.1.9-old.md"))
    subprocess.run(["git", "commit", "-qam", "fl"], cwd=proj.root, check=True)
    proj.set_leaf()
    res = _run(proj, f"rm {OLD}")
    assert res.returncode == BLOCKED, res.stderr


def test_the_versioned_plan_index_keeps_a_spec(proj: Project) -> None:
    link = "- [ISS-3.9](issues/ISS-3-bug/ISS-3.9-old.md)"
    proj.write("docs/plan/PLAN.md", "# Plan\n\n" + INDEX.format(body=link))
    subprocess.run(["git", "commit", "-qam", "plan"], cwd=proj.root, check=True)
    proj.write("docs/plan/PLAN.md", "# Plan\n")
    res = _run(proj, f"rm {ISSUE_OLD}")
    assert res.returncode == BLOCKED, res.stderr


@pytest.mark.parametrize(
    ("rel", "text"),
    [
        ("docs/plan/PLAN.md", "# Plan\nsee issues/ISS-3-bug/ISS-3.9-old.md\n"),
        ("docs/plan/issues/ISS-3-bug.md", "# ISS-3\n- see ISS-3.9-old.md\n"),
        ("docs/plan/issues/ISS-3-bug/ISS-3.1-new.md", "# ISS-3.1\nafter ISS-3.9-old.md\n"),
        ("docs/plan/phase-01-users.md", "# Phase\n- issues/ISS-3-bug/ISS-3.9-old.md\n"),
    ],
)
def test_a_plan_file_that_is_not_derived_keeps_a_spec(proj: Project, rel: str, text: str) -> None:
    proj.write(rel, text)
    res = _run(proj, f"rm {ISSUE_OLD}")
    assert res.returncode == BLOCKED, (rel, res.stderr)


def test_an_unreadable_plan_file_keeps_every_spec(proj: Project) -> None:
    os.symlink("/nonexistent/x.md", proj.root / "docs/plan/broken.md")
    res = _run(proj, f"rm {OLD}")
    assert res.returncode == BLOCKED, res.stderr


@pytest.mark.parametrize(
    "cmd",
    [
        f"rm {FOLDER}/1.1.9-*.md",
        f"rm {FOLDER}/1.1.9-old.m?",
        f"rm -r {OLD}",
        f"rm -rf {OLD}",
        f"rm -i {OLD}",
        f"git rm -r {OLD}",
        f"git rm ':(glob){OLD}'",
        f"mv -t /tmp {OLD}",
        f"unlink {OLD}",
        f"shred -u {OLD}",
        f"rm -rf {FOLDER}",
        f"rmdir {FOLDER}/empty",
        "rm -rf docs/plan",
        "rm -rf docs",
        "mv docs /tmp/docs",
        f"find {FOLDER} -name '1.1.9-*' -delete",
        "find docs -delete",
        f"echo {OLD} | xargs rm",
        f"git clean -f {FOLDER}",
        "python3 -c \"import shutil; shutil.rmtree('docs/plan')\"",
        "rm -rf $D/plan",
        "rm docs/plan/PLAN.md.orig",
        "rm docs/plan/notes.txt",
        f"rm {FOLDER}/notes.txt",
        "rm docs/plan/phase-02-new.md",
        "rm docs/plan/issues/ISS-4-new.md",
    ],
)
def test_every_other_removal_under_docs_plan_is_blocked(proj: Project, cmd: str) -> None:
    (proj.root / FOLDER / "empty").mkdir()
    for rel in (
        "docs/plan/PLAN.md.orig",
        "docs/plan/notes.txt",
        f"{FOLDER}/notes.txt",
        "docs/plan/phase-02-new.md",
        "docs/plan/issues/ISS-4-new.md",
    ):
        proj.write(rel, "x\n")
    res = _run(proj, cmd)
    assert res.returncode == BLOCKED, (cmd, res.stderr)


def test_links_are_never_followed(proj: Project) -> None:
    link = f"{FOLDER}/1.1.6-link.md"
    os.symlink("1.1.9-old.md", proj.root / link)
    os.symlink("phase-01-users", proj.root / "docs/plan/phase-01-alias")
    for cmd in (f"rm {link}", "rm docs/plan/phase-01-alias/1.1.9-old.md"):
        res = _run(proj, cmd)
        assert res.returncode == BLOCKED, (cmd, res.stderr)


@pytest.mark.parametrize(
    ("cmd", "rc"),
    [
        ("rsync -a /tmp/seed/ docs/", 0),
        ("cp -r /tmp/seed docs/plan/phase-01-users", 0),
        ("rsync -a --delete /tmp/seed/ docs/", BLOCKED),
        ("rsync -a --del /tmp/seed/ docs/plan/", BLOCKED),
        ("cp -r /tmp/plan docs/", 0),
        (f"rsync --remove-source-files {OLD} /tmp/", BLOCKED),
        (f"rsync --remove-source-files {FOLDER}/1.1.1-user-entity.md /tmp/", BLOCKED),
        ("rsync --remove-source-files src/pkg/domain/user.py /tmp/", BLOCKED),
    ],
)
def test_tree_copies_write_the_plan_but_never_remove_from_it(
    proj: Project, cmd: str, rc: int
) -> None:
    res = _run(proj, cmd)
    assert res.returncode == rc, (cmd, res.stderr)


def test_a_reference_from_any_plan_file_keeps_the_spec(proj: Project) -> None:
    proj.write("docs/plan/README.txt", f"see {OLD}\n")
    res = _run(proj, f"rm {OLD}")
    assert res.returncode == BLOCKED, res.stderr


@pytest.mark.parametrize(
    "rel",
    [
        "docs/plan/phase-backup/notes.md",
        "docs/plan/phase-01-users/notes.md",
        "docs/plan/issues/ISS-3-bug/notes.md",
        "docs/plan/issues/old/ISS-3.9-old.md",
    ],
)
def test_only_a_subtask_spec_name_can_be_pruned(proj: Project, rel: str) -> None:
    proj.write(rel, "x\n")
    res = _run(proj, f"rm {rel}")
    assert res.returncode == BLOCKED, (rel, res.stderr)


def test_a_linked_plan_entry_is_not_removed(proj: Project, tmp_path: Path) -> None:
    target = tmp_path / "elsewhere.md"
    target.write_text("x\n", encoding="utf-8")
    (proj.root / "docs/plan/linked.md").symlink_to(target)
    (proj.root / f"{FOLDER}/1.1.5-linked.md").symlink_to(target)
    for cmd in ("rm docs/plan/linked.md", f"rm {FOLDER}/1.1.5-linked.md"):
        res = _run(proj, cmd)
        assert res.returncode == BLOCKED, (cmd, res.stderr)


@pytest.mark.parametrize(
    "cmd",
    [
        f"git add {OLD} && git rm -f {OLD}",
        f"git add {OLD}; rm {OLD}",
        "rm -rf docs/{plan,old}",
        "printf '%s\\n' plan | xargs -I{} rm 'docs/{}/PLAN.md'",
        "ln -sfT /tmp/replacement docs/plan/PLAN.md",
        f"mv {OLD} docs/plan/PLAN.md",
    ],
)
def test_review_round_2_is_blocked(proj: Project, cmd: str) -> None:
    res = _run(proj, cmd)
    assert res.returncode == BLOCKED, (cmd, res.stderr)


def test_an_encoded_link_keeps_a_spec(proj: Project) -> None:
    proj.write("docs/plan/PLAN.md", "# Plan\n- [old](phase-01-users/1.1.9-%6Fld.md)\n")
    res = _run(proj, f"rm {OLD}")
    assert res.returncode == BLOCKED, res.stderr


@pytest.mark.parametrize(
    "rel", ["docs/plan/issues/ISS-3-bug/ISS-4.9-notes.md", f"{FOLDER}/2.1.1-other.md"]
)
def test_a_spec_outside_its_own_folder_is_not_pruned(proj: Project, rel: str) -> None:
    proj.write(rel, "x\n")
    res = _run(proj, f"rm {rel}")
    assert res.returncode == BLOCKED, (rel, res.stderr)


@pytest.mark.parametrize(
    "cmd",
    [
        f"g\\it add {OLD} && rm {OLD}",
        f"printf 'see phase-01-users/1.1.9-old.md' >> docs/plan/PLAN.md && rm {OLD}",
        f"true; rm {OLD}",
        f'rm {OLD} < "$(git add {OLD})"',
        "mv -tdocs/plan /tmp/PLAN.md",
        "git checkout HEAD 'docs/plan/*.md'",
        "ln -sbT /tmp/replacement docs/plan/PLAN.md",
        "cp --backup /tmp/x docs/plan/PLAN.md",
    ],
)
def test_review_round_3_is_blocked(proj: Project, cmd: str) -> None:
    res = _run(proj, cmd)
    assert res.returncode == BLOCKED, (cmd, res.stderr)


def test_a_json_escaped_name_in_the_versioned_plan_keeps_a_spec(proj: Project) -> None:
    proj.write("feature_list.json", '{"spec": "docs/plan/phase-01-users/1.1.9-\\u006fld.md"}')
    subprocess.run(["git", "commit", "-qam", "fl"], cwd=proj.root, check=True)
    proj.set_leaf()
    res = _run(proj, f"rm {OLD}")
    assert res.returncode == BLOCKED, res.stderr


@pytest.mark.parametrize(
    "rel",
    [f"{FOLDER}/1.1.9-README.md", "docs/plan/phase-1-users/1.1.9-x.md", f"{FOLDER}/1.1.9-a_b.md"],
)
def test_a_name_sync_plan_rejects_is_not_pruned(proj: Project, rel: str) -> None:
    proj.write(rel, "x\n")
    res = _run(proj, f"rm {rel}")
    assert res.returncode == BLOCKED, (rel, res.stderr)
