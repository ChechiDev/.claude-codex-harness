"""Issue #149 end to end: the fly-in phase 02 case on an installed throwaway project.

Phase 01 is done: 1.1.1 built greet() and sealed its oracle. In phase 02, subtask
2.1.1 changes the greeting and declares the done oracle in `migrates:`. The task gate
freezes that list in the task seal, the plan gate migrates exactly that oracle (Codex
rewrites it, the harness re-seals its owner manifest with a migration record), and
the close commits exactly the migrated paths. Codex and gh are the fakes of i0_cycle.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from i0_cycle import FAKE_CODEX, fake_tools, gate, git, hook, stack_step
from i0_projects import Installed, install_project

pytestmark = pytest.mark.e2e  # real install.sh / make check (#68)

PLAN_MD = "# Project plan\n\n## Vision\nA tiny greeting library.\n"
PHASE1 = "docs/plan/phase-01-greetings.md"
PHASE2 = "docs/plan/phase-02-informal.md"
PHASE1_MD = (
    "# Phase 01 — Greetings\n- goal: say hello.\n\n"
    "## 1.1 Greeting\n- layer: domain\n- goal: a greet function.\n"
)
PHASE2_MD = (
    "# Phase 02 — Informal\n- goal: greet informally.\n\n"
    "## 2.1 Informal greeting\n- layer: domain\n- goal: greet with Hi.\n"
)
SPEC1 = "docs/plan/phase-01-greetings/1.1.1-greet.md"
SPEC2 = "docs/plan/phase-02-informal/2.1.1-informal.md"
CODE = "src/demo/greet.py"
ORACLE = "tests/acceptance/test_1.1.1.py"
ORACLE2 = "tests/acceptance/test_2.1.1.py"
OTHER = "tests/acceptance/test_1.1.2.py"
OWNER = "progress/acceptance_1.1.1.sha256"
RECORD = "progress/oracle_migrations/2.1.1.json"
SNAPSHOT = "progress/task_migrations_2.1.json"
TASK_SEAL = "progress/plan_task_2.1.sha256"


def _oracle(sid: str, word: str) -> str:
    return (
        f'"""Acceptance test of {sid}."""\n\nfrom demo.greet import greet\n\n\n'
        "def test_ac1_greets() -> None:\n"
        '    """AC1: greets by name."""\n'
        f'    assert greet("Ana") == "{word}, Ana!"\n'
    )


def _code(word: str) -> str:
    return (
        '"""Greeting."""\n\n\ndef greet(name: str) -> str:\n'
        '    """Return a greeting for name."""\n'
        f'    return f"{word}, {{name}}!"\n'
    )


def _spec(sid: str, status: str, migrates: list[str]) -> str:
    listed = "".join(f"  - {rel}\n" for rel in migrates)
    block = f"- migrates:\n{listed}" if migrates else ""
    return (
        f"# {sid} Greet\n- status: {status}\n- layer: domain\n- depends: none\n"
        f"- files:\n  - {CODE}\n{block}"
        "- acceptance:\n"
        f"  - AC1 | greets by name | tests/acceptance/test_{sid}.py::test_ac1_greets\n"
    )


REFERENCE = (
    "---\nid: 1.1.1\ndate: 2026-12-06\nalias: greet\ntags: [t]\n---\n"
    "<!-- section: concept -->\n<!-- section: planning -->\n<!-- section: execution -->\n"
    "<!-- section: problems -->\n<!-- section: files -->\n"
)
# The fake Codex: a task gate, and a plan gate that also rewrites I0_MIGRATE (and,
# for the negative case, I0_ROGUE: an oracle the spec does not declare).
MIGRATING_CODEX = (
    FAKE_CODEX.replace(
        '  phase)   verdict "progress/phase_review_$id.md" PHASE_APPROVED ;;\n',
        '  phase)   verdict "progress/phase_review_$id.md" PHASE_APPROVED ;;\n'
        '  task)    verdict "progress/task_review_$id.md" TASK_APPROVED ;;\n',
    )
    .replace(
        'printf \'%s\' "$I0_ACCEPTANCE_BODY" > "$I0_ACCEPTANCE"\n',
        'printf \'%s\' "$I0_ACCEPTANCE_BODY" > "$I0_ACCEPTANCE"\n'
        '           [ -z "${I0_MIGRATE:-}" ] || printf \'%s\' "$I0_MIGRATE_BODY" > "$I0_MIGRATE"\n'
        '           [ -z "${I0_ROGUE:-}" ] || printf \'# rogue\\n\' >> "$I0_ROGUE"\n',
    )
    .replace(
        'verdict "progress/plan_review_$id.md" PLAN_APPROVED ;;\n',
        'verdict "progress/plan_review_$id.md" PLAN_APPROVED\n'
        '           printf \'\\n%s\\n\' "${I0_CHANGES:-}" >> "progress/plan_review_$id.md" ;;\n',
    )
)


def _ok(res: object, what: str) -> None:
    rc = getattr(res, "returncode")  # noqa: B009 - CompletedProcess
    out = getattr(res, "stdout", "") + getattr(res, "stderr", "")  # noqa: B009
    assert rc == 0, f"{what} failed (rc={rc}):\n{out}"


def _write(project: Installed, rel: str, text: str) -> None:
    path = project.root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _verdict(project: Installed, name: str, verdict: str) -> None:
    _write(project, f"progress/{name}", f"# Review\n\n**Verdict:** {verdict}\n")


def _seal(project: Installed, *what: str) -> None:
    _ok(project.run("python3", "harness/_guard.py", "seal", *what), f"seal {what}")


def _phase_01_done(project: Installed) -> None:
    """Phase 01 approved, built and closed as fly-in's: 1.1.1 and 1.1.2 done, sealed."""
    _write(project, "docs/plan/PLAN.md", PLAN_MD)
    _write(project, PHASE1, PHASE1_MD)
    _write(project, PHASE2, PHASE2_MD)
    _ok(project.make("plan"), "make plan (phases)")
    _verdict(project, "roadmap_review.md", "ROADMAP_APPROVED")
    _seal(project, "roadmap")
    _verdict(project, "phase_review_01.md", "PHASE_APPROVED")
    _seal(project, "phase", "01")
    _write(project, SPEC1, _spec("1.1.1", "done", []))
    _write(project, SPEC1.replace("1.1.1", "1.1.2"), _spec("1.1.2", "done", []))
    _ok(project.make("plan"), "make plan 01")
    _verdict(project, "task_review_1.1.md", "TASK_APPROVED")
    _seal(project, "task", "1.1")
    _write(project, ORACLE, _oracle("1.1.1", "Hello"))
    _write(
        project,
        OTHER,
        '"""Acceptance test of 1.1.2."""\n\n\ndef test_ac1_greets() -> None:\n'
        '    """AC1: kept."""\n',
    )
    _write(project, CODE, _code("Hello"))
    for sid in ("1.1.1", "1.1.2"):
        _verdict(project, f"plan_review_{sid}.md", "PLAN_APPROVED")
        _verdict(project, f"review_{sid}.md", "APPROVED")
        _write(project, f"docs/reference/{sid}-greet.md", REFERENCE.replace("1.1.1", sid))
        _seal(project, sid)
    matrix = (
        "\n## Traceability\n\n| Point | Test | Status |\n|---|---|---|\n"
        "| goal | tests/acceptance/test_1.1.1.py::test_ac1_greets | met |\n"
    )
    for name, verdict in (("task_close_1.1.md", "TASK_CLOSE_APPROVED"),
                          ("phase_close_01.md", "PHASE_CLOSE_APPROVED")):  # fmt: skip
        _write(project, f"progress/{name}", f"# Review\n\n**Verdict:** {verdict}\n{matrix}")


def _no_open_prs(gh: Path) -> None:
    """The task gate reads the open PRs of `origin` (claim): answer `gh pr list` with none."""
    gh.write_text(
        gh.read_text().replace(
            'if [ "$1 $2" = "pr view" ]',
            'if [ "$1 $2" = "pr list" ]; then echo "[]"; exit 0; fi\nif [ "$1 $2" = "pr view" ]',
            1,
        )
    )


def _setup(tmp_path: Path) -> tuple[Installed, dict[str, str]]:
    """Phase 01 done and committed; phase 02 approved; task 2.1 gated (real gate)."""
    project = install_project(tmp_path, "python")
    env = fake_tools(project, tmp_path, ORACLE2, _oracle("2.1.1", "Hi"), SPEC2)
    (tmp_path / "fakebin" / "codex").write_text(MIGRATING_CODEX)
    _no_open_prs(tmp_path / "fakebin" / "gh")
    env["I0_PR_OWNER"] = "2.1"
    stack_step(project, env)
    _phase_01_done(project)
    git(project, "add", "-A")
    git(project, "commit", "-qm", "phase 01 done")
    _ok(project.make("check"), "make check after phase 01")
    assert git(project, "status", "--porcelain") == ""
    git(project, "push", "-q", "origin", "main")
    branch = project.run("python3", "harness/_harness.py", "branch", "2.1").stdout.strip()
    git(project, "switch", "-qc", branch)
    _verdict(project, "phase_review_02.md", "PHASE_APPROVED")
    _seal(project, "phase", "02")
    _write(project, SPEC2, _spec("2.1.1", "pending", [ORACLE]))
    _ok(project.make("plan"), "make plan 2.1")
    _ok(gate(project, env, "task", "2.1"), "task gate 2.1")
    assert json.loads((project.root / SNAPSHOT).read_text()) == {"2.1.1": [ORACLE]}
    assert SNAPSHOT in (project.root / TASK_SEAL).read_text()
    _write(project, SPEC2, _spec("2.1.1", "in_progress", [ORACLE]))
    _ok(project.make("plan"), "make plan 2.1.1 started")
    env = {**env, "I0_MIGRATE": ORACLE, "I0_MIGRATE_BODY": _oracle("1.1.1", "Hi")}
    return project, env


def _committed(project: Installed) -> set[str]:
    return set(git(project, "show", "--name-only", "--format=", "HEAD").splitlines())


@pytest.mark.parametrize("replan", [False, True])
def test_task_subtask_migrates_a_done_oracle_and_closes_in_one_commit(
    tmp_path: Path, replan: bool
) -> None:
    """With `replan`, a second plan gate (issue #125) corrects the migrated oracle again:
    the record keeps its first old hash and takes the new bytes (Codex M4)."""
    project, env = _setup(tmp_path)
    old = (project.root / OWNER).read_text()
    _ok(gate(project, env, "plan", "2.1.1"), "plan gate 2.1.1 (migrates)")
    assert (project.root / ORACLE).read_text() == _oracle("1.1.1", "Hi")
    first = json.loads((project.root / RECORD).read_text())["paths"][ORACLE]
    if replan:
        body = _oracle("1.1.1", "Hi").replace("by name", "by name, informally")
        changes = "## Oracle changes\n- test_1.1.1.py::test_ac1_greets: criterion changed → AC1."
        env = {**env, "I0_MIGRATE_BODY": body, "I0_CHANGES": changes}
        _ok(gate(project, env, "plan", "2.1.1"), "re-plan 2.1.1 (migrates again)")
        assert (project.root / ORACLE).read_text() == body
        again = json.loads((project.root / RECORD).read_text())["paths"][ORACLE]
        assert again["old"] == first["old"] and again["new"] != first["new"]
    record = json.loads((project.root / RECORD).read_text())
    assert list(record["paths"]) == [ORACLE]
    assert record["paths"][ORACLE]["owners"] == [OWNER]
    assert (project.root / OWNER).read_text() != old
    assert project.make("check").returncode != 0, "both oracles are red first"
    payload = {"tool_name": "Write", "tool_input": {"file_path": str(project.root / CODE)}}
    assert hook(project, "guard_write.sh", json.dumps(payload)).returncode == 0
    (project.root / CODE).write_text(_code("Hi"))
    _ok(project.make("check"), "make check after the implementation")
    _ok(gate(project, env, "code", "2.1.1"), "code gate 2.1.1")
    before = int(git(project, "rev-list", "--count", "HEAD"))
    _ok(gate(project, env, "doc", "2.1.1"), "close 2.1.1")
    assert int(git(project, "rev-list", "--count", "HEAD")) == before + 1
    committed = _committed(project)
    assert {ORACLE, OWNER, RECORD, ORACLE2, SNAPSHOT, TASK_SEAL, SPEC2, CODE} <= committed
    assert OTHER not in committed
    assert git(project, "status", "--porcelain") == ""
    _ok(project.make("check"), "final make check")


def test_plan_gate_that_rewrites_an_undeclared_oracle_fails_closed(tmp_path: Path) -> None:
    project, env = _setup(tmp_path)
    owner = (project.root / OWNER).read_text()
    res = gate(project, {**env, "I0_ROGUE": OTHER}, "plan", "2.1.1")
    assert res.returncode != 0
    out = res.stdout + res.stderr
    assert f"{OTHER} changed but is not in the approved migrates: of 2.1.1" in out
    assert not (project.root / RECORD).exists()
    assert (project.root / OWNER).read_text() == owner
