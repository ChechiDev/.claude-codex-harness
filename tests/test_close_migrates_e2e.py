"""An issue subtask with `migrates:` from its plan gate to its close commit (fly-in ISS-6).

ISS-14.1 adds greet() and seals its oracle; ISS-14.2 changes the greeting and migrates
that oracle (declared in `migrates:` as a path). Its close must commit the migrated
oracle, the re-sealed owner manifest and the migration record, plus what an earlier
`issue.sh publish` left of the draft gate. A close that failed after the doc gate (spec
done, message waiting) is resumed by re-running the code gate and then `close`, after
the toolkit changed under the code approval. Codex and gh are the fakes of i0_cycle.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from conftest import TOOLKIT
from i0_cycle import FAKE_CODEX, fake_tools, gate, git, hook, spec
from i0_projects import Installed, install_project
from test_i0_issue_cycle import CODE, CODE_BODY, IID, ORACLE, ORACLE_BODY, _gh_env, _ok, _run

pytestmark = pytest.mark.e2e  # real install.sh / make check (#68)

SKIP = shutil.ignore_patterns(".git", ".venv", "*.pyc", "*_cache", "scratchpad", "catalog")

SID2 = f"{IID}.2"
ORACLE2 = f"tests/acceptance/test_{SID2}.py"
SPEC_DIR = f"docs/plan/issues/{IID}-add-a-greeting"
SPEC1 = f"{SPEC_DIR}/{IID}.1-greet.md"
SPEC2 = f"{SPEC_DIR}/{SID2}-greet.md"
OWNER = f"progress/acceptance_{IID}.1.sha256"
RECORD = f"progress/oracle_migrations/{SID2}.json"
DRAFT_HISTORY = "progress/review_history/issue-draft.md"
DRAFT_RECEIPT = "progress/verdict_issue_draft_review.md.sha256"
MIGRATED_BODY = ORACLE_BODY.replace('"Hello, Ana!"', '"Hi, Ana!"')
ORACLE2_BODY = (
    f'"""Acceptance test of {SID2}."""\n\nfrom demo.greet import greet\n\n\n'
    "def test_ac1_greets() -> None:\n"
    '    """AC1: greets by name, informally."""\n'
    '    assert greet("Bo") == "Hi, Bo!"\n'
)
CODE2_BODY = CODE_BODY.replace("Hello", "Hi")
# The plan gate of a leaf with `migrates:`: Codex also rewrites the declared oracle.
MIGRATING_CODEX = FAKE_CODEX.replace(
    'printf \'%s\' "$I0_ACCEPTANCE_BODY" > "$I0_ACCEPTANCE"\n',
    'printf \'%s\' "$I0_ACCEPTANCE_BODY" > "$I0_ACCEPTANCE"\n'
    '           [ -z "${I0_MIGRATE:-}" ] || printf \'%s\' "$I0_MIGRATE_BODY" > "$I0_MIGRATE"\n',
)


def _setup(tmp_path: Path, toolkit: Path = TOOLKIT) -> tuple[Installed, dict[str, str]]:
    """Issue ISS-14 started, both subtasks specified, issue gate approved."""
    project = install_project(tmp_path, "python", toolkit)
    env = _gh_env(tmp_path, fake_tools(project, tmp_path, ORACLE, ORACLE_BODY, SPEC1))
    assert MIGRATING_CODEX != FAKE_CODEX
    (tmp_path / "fakebin" / "codex").write_text(MIGRATING_CODEX)
    git(project, "push", "-q", "origin", "main")
    git(project, "fetch", "-q", "origin")
    _ok(_run(project, env, "make", "-s", "issue", "N=14"), "make issue")
    _ok(_run(project, env, "make", "-s", "issue-start", "N=14"), "make issue-start")
    first = spec([CODE], ORACLE, "in_progress").replace("# 1.1.1 ", f"# {IID}.1 ")
    second = (
        spec([CODE], ORACLE2, "pending")
        .replace("# 1.1.1 ", f"# {SID2} ")
        .replace("- depends: none", f"- depends: {IID}.1")
        .replace("- acceptance:", f"- migrates:\n  - {ORACLE}\n- acceptance:")
    )
    (project.root / SPEC_DIR).mkdir(parents=True)
    (project.root / SPEC1).write_text(first)
    (project.root / SPEC2).write_text(second)
    _ok(project.make("plan"), "make plan")
    _ok(gate(project, env, "issue", IID), "issue gate")
    snapshot = json.loads((project.root / f"progress/issue_migrations_{IID}.json").read_text())
    assert snapshot == {SID2: [ORACLE]}
    return project, env


def _implement(project: Installed, body: str) -> None:
    payload = {"tool_name": "Write", "tool_input": {"file_path": str(project.root / CODE)}}
    assert hook(project, "guard_write.sh", json.dumps(payload)).returncode == 0
    (project.root / CODE).write_text(body)
    _ok(project.make("check"), "make check after the implementation")


def _first_leaf(project: Installed, env: dict[str, str]) -> None:
    _ok(gate(project, env, "plan", f"{IID}.1"), "plan gate 1")
    _implement(project, CODE_BODY)
    _ok(gate(project, env, "code", f"{IID}.1"), "code gate 1")
    _ok(gate(project, env, "doc", f"{IID}.1"), "close 1")
    assert git(project, "status", "--porcelain") == ""


def _second_leaf_until_code(project: Installed, env: dict[str, str]) -> dict[str, str]:
    """ISS-14.2 started, plan gate migrating ORACLE, implemented, code approved."""
    spec2 = project.root / SPEC2
    spec2.write_text(spec2.read_text().replace("- status: pending", "- status: in_progress"))
    env = {**env, "I0_ACCEPTANCE": ORACLE2, "I0_ACCEPTANCE_BODY": ORACLE2_BODY,
           "I0_MIGRATE": ORACLE, "I0_MIGRATE_BODY": MIGRATED_BODY, "I0_SPEC": SPEC2}  # fmt: skip
    _ok(project.make("plan"), "make plan 2")
    _ok(gate(project, env, "plan", SID2), "plan gate 2 (migrates)")
    assert (project.root / ORACLE).read_text() == MIGRATED_BODY
    record = json.loads((project.root / RECORD).read_text())
    assert list(record["paths"]) == [ORACLE]
    assert record["paths"][ORACLE]["owners"] == [OWNER]
    assert project.make("check").returncode != 0, "both oracles are red first"
    _implement(project, CODE2_BODY)
    _ok(gate(project, env, "code", SID2), "code gate 2")
    return env


def _draft_leftovers(project: Installed) -> None:
    """What an older `issue.sh publish` left in the tree (fly-in): history + orphan receipt."""
    (project.root / DRAFT_HISTORY).write_text("# Review history: draft\n")
    (project.root / DRAFT_RECEIPT).write_text(
        "0" * 64 + "  progress/issue_draft_review.md  issue-draft\n"
    )


def _committed(project: Installed) -> set[str]:
    return set(git(project, "show", "--name-only", "--format=", "HEAD").splitlines())


def test_issue_with_migrates_closes_in_one_commit(tmp_path: Path) -> None:
    project, env = _setup(tmp_path)
    _first_leaf(project, env)
    env = _second_leaf_until_code(project, env)
    _draft_leftovers(project)
    before = int(git(project, "rev-list", "--count", "HEAD"))
    _ok(gate(project, env, "doc", SID2), "close 2 (doc gate)")
    assert int(git(project, "rev-list", "--count", "HEAD")) == before + 1
    assert git(project, "log", "-1", "--format=%s").endswith(f"[{SID2}]")
    assert {ORACLE, OWNER, RECORD, ORACLE2, DRAFT_HISTORY, DRAFT_RECEIPT} <= _committed(project)
    assert git(project, "status", "--porcelain") == ""
    _ok(project.make("check"), "final make check")


# The scope before this fix: `migrates:` paths and the draft leftovers were not admitted.
FIXED_LINE = (
    "        self.exact |= _migrated(sid, kind, owner, leaf, root) | _draft_leftovers(root)\n"
)


def test_failed_close_resumes_after_the_toolkit_fix(tmp_path: Path) -> None:
    """fly-in ISS-6.1: with the old scope the close fails after the doc gate (spec done,
    message waiting, nothing committed). Updating the toolkit makes the code approval
    stale; re-running the code gate on the done leaf and then `close` commits it."""
    toolkit = tmp_path / "toolkit"
    shutil.copytree(TOOLKIT, toolkit, symlinks=True, ignore=SKIP)
    scope = toolkit / "lib/_close_scope.py"
    fixed = scope.read_text()
    assert fixed.count(FIXED_LINE) == 1
    scope.write_text(fixed.replace(FIXED_LINE, ""))
    project, env = _setup(tmp_path, toolkit)
    _first_leaf(project, env)
    env = _second_leaf_until_code(project, env)
    _draft_leftovers(project)
    head = git(project, "rev-parse", "HEAD")
    res = gate(project, env, "doc", SID2)
    assert res.returncode != 0
    assert "touches paths outside its manifest" in res.stderr
    for rel in (ORACLE, OWNER, DRAFT_HISTORY, DRAFT_RECEIPT):
        assert f"'{rel}' changed but is outside the close manifest" in res.stderr
    assert git(project, "rev-parse", "HEAD") == head
    assert "- status: done" in (project.root / SPEC2).read_text()
    assert (project.root / f"progress/close_{SID2}.msg").is_file()
    scope.write_text(fixed)  # the toolkit update
    res = gate(project, env, "close", SID2)
    assert res.returncode != 0 and "the code approval is stale" in res.stderr
    _ok(gate(project, env, "code", SID2), "code gate re-run on the done leaf")
    _ok(gate(project, env, "close", SID2), "close retry")
    assert git(project, "rev-parse", "HEAD~1") == head
    assert git(project, "log", "-1", "--format=%s").endswith(f"[{SID2}]")
    assert {ORACLE, OWNER, RECORD, SPEC2, DRAFT_HISTORY, DRAFT_RECEIPT} <= _committed(project)
    assert git(project, "status", "--porcelain") == ""
