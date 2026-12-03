"""Delivery 3b (design-orchestrated.md §3.1-§3.2): fewer planning-gate rejections.

`validate` (make check), `task-ready` and `issue-ready` check every open subtask spec
for the mistakes Codex keeps rejecting: a `depends:` cycle, a file shared with another
subtask of the same task (or issue) with no `depends:` order between them, a criterion
without its test, and a `## Context` path that does not exist. A spec its phase/task/
issue gate has not sealed yet FAILs; an already sealed one (work in flight) only WARNs;
done/baseline are exempt. The spec budget (~10 KB, 8 criteria, no decision or re-plan
history inside) is always a WARN.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import _plan_lint
import pytest
from conftest import TOOLKIT, Plan

SPEC_DIR = "docs/plan/phase-01-p01"


def _guard(plan: Plan, *args: str) -> subprocess.CompletedProcess[str]:
    return plan.run_py("_guard.py", *args)


def _task_flow(plan: Plan, *tasks: str) -> Plan:
    """Roadmap + phase 01 approved and sealed with its tasks only (no specs yet)."""
    plan.phase("01", *tasks).phase("02").approve_roadmap().sync()
    assert _guard(plan, "seal", "roadmap").returncode == 0
    plan.approve_phase("01")
    res = _guard(plan, "seal", "phase", "01")
    assert res.returncode == 0, res.stdout + res.stderr
    return plan


def _ac(n: int, sid: str) -> str:
    return f"  - AC{n} | works {n} | tests/acceptance/test_{sid}.py::test_ac{n}\n"


def _write(  # noqa: PLR0913
    plan: Plan,
    sid: str,
    *,
    status: str = "pending",
    depends: str = "none",
    files: tuple[str, ...] | None = None,
    acceptance: str | None = None,
    body: str = "",
    sync: bool = True,
) -> None:
    """A spec written at the task kickoff, then `make plan` (unless `sync` is off)."""
    files = files if files is not None else (f"src/app/m{sid.replace('.', '')}.py",)
    acceptance = acceptance if acceptance is not None else _ac(1, sid)
    text = (
        f"# {sid} Sub {sid}\n- status: {status}\n- layer: domain\n- depends: {depends}\n"
        "- files:\n"
        + "".join(f"  - {f}\n" for f in files)
        + "- acceptance:\n"
        + acceptance
        + "\n## Description\nd.\n"
        + body
    )
    folder = plan.root / SPEC_DIR
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{sid}-s.md").write_text(text)
    if not sync:
        return
    res = plan.run_py("sync_plan.py")
    assert res.returncode == 0, res.stdout + res.stderr


def _approve_task(plan: Plan, tid: str) -> None:
    plan.verdict(f"task_review_{tid}.md", "TASK_APPROVED")
    res = _guard(plan, "seal", "task", tid)
    assert res.returncode == 0, res.stdout + res.stderr


def _task_ready(plan: Plan, tid: str = "1.1") -> subprocess.CompletedProcess[str]:
    return plan.run_py("_harness.py", "task-ready", tid)


def _lines(text: str, level: str) -> list[str]:
    return [line for line in text.splitlines() if level in line]


# ── depends: cycles ──────────────────────────────────────────────────────────


def test_cycle_in_an_unsealed_spec_fails_validate_and_task_ready(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", depends="1.1.2", sync=False)
    _write(plan, "1.1.2", depends="1.1.1")
    res = plan.validate()
    assert res.returncode == 1, res.stdout
    fails = _lines(res.stdout, "FAIL")
    assert any("cycle" in line and "1.1.1" in line and "1.1.2" in line for line in fails)
    ready = _task_ready(plan)
    assert ready.returncode == 1
    assert "cycle" in ready.stdout


def test_self_dependency_is_a_cycle(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", depends="1.1.1")
    res = plan.validate()
    assert res.returncode == 1
    assert any("cycle" in line for line in _lines(res.stdout, "FAIL"))


def test_cycle_in_a_sealed_spec_only_warns(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", depends="1.1.2", sync=False)
    _write(plan, "1.1.2", depends="1.1.1")
    _approve_task(plan, "1.1")
    res = plan.validate()
    assert res.returncode == 0, res.stdout
    assert any("cycle" in line for line in _lines(res.stdout, "WARN"))
    assert not any("cycle" in line for line in _lines(res.stdout, "FAIL"))


def test_every_subtask_on_a_cycle_is_named(plan: Plan) -> None:
    """1.1.1 -> 1.1.2, 1.1.3; 1.1.2 -> 1.1.1; 1.1.3 -> 1.1.2: all three are on it."""
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", depends="1.1.2, 1.1.3", sync=False)
    _write(plan, "1.1.2", depends="1.1.1", sync=False)
    _write(plan, "1.1.3", depends="1.1.2")
    fails = _lines(plan.validate().stdout, "FAIL")
    assert any("cycle" in f and all(i in f for i in ("1.1.1", "1.1.2", "1.1.3")) for f in fails)


def test_a_done_subtask_adds_no_cycle_edge(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", status="done", depends="1.1.2", sync=False)
    _write(plan, "1.1.2", depends="1.1.1")
    assert "cycle" not in plan.validate().stdout


def test_cycle_search_handles_long_chains_without_recursion() -> None:
    graph = {f"1.1.{n}": [f"1.1.{n + 1}"] for n in range(1, 5000)}
    graph["1.1.5000"] = ["1.1.1"]
    groups = _plan_lint._components(graph)
    assert len(groups) == 1 and len(groups[0]) == 5000
    graph["1.1.5000"] = []
    assert _plan_lint._components(graph) == []


def test_cycle_search_is_linear_on_a_large_ring() -> None:
    import time

    graph = {f"1.1.{n}": [f"1.1.{n % 20000 + 1}"] for n in range(1, 20001)}
    start = time.perf_counter()
    assert len(_plan_lint._components(graph)[0]) == 20000
    assert time.perf_counter() - start < 2


# ── a file shared without a depends: order ───────────────────────────────────


def test_shared_file_without_depends_fails(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", files=("src/app/shared.py",))
    _write(plan, "1.1.2", files=("src/app/shared.py", "src/app/other.py"))
    res = plan.validate()
    assert res.returncode == 1, res.stdout
    fails = _lines(res.stdout, "FAIL")
    assert any(
        "src/app/shared.py" in line and "1.1.1" in line and "1.1.2" in line for line in fails
    ), res.stdout
    assert "src/app/shared.py" in _task_ready(plan).stdout


def test_shared_file_with_a_direct_or_transitive_depends_is_fine(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", files=("src/app/shared.py",))
    _write(plan, "1.1.2", depends="1.1.1")
    _write(plan, "1.1.3", depends="1.1.2", files=("src/app/shared.py",))
    res = plan.validate()
    assert res.returncode == 0, res.stdout
    assert "shared.py" not in res.stdout


def test_shared_file_with_a_done_subtask_is_exempt(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", status="done", files=("src/app/shared.py",))
    _write(plan, "1.1.2", files=("src/app/shared.py",))
    res = plan.validate()
    assert "shared.py" not in res.stdout


def test_shared_file_across_tasks_is_not_reported(plan: Plan) -> None:
    """Tasks run in order (task-close gate in between): only the same task or issue
    can interleave."""
    _task_flow(plan, "1.1", "1.2")
    _write(plan, "1.1.1", files=("src/app/shared.py",))
    _write(plan, "1.2.1", files=("src/app/shared.py",))
    assert "shared.py" not in plan.validate().stdout


# ── one test per criterion ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    "line",
    [
        "  - AC2 | also works\n",
        "  - AC2 | also works | \n",
        "  - AC2 also works\n",
        "  - AC2 |  | tests/acceptance/test_1.1.1.py::test_ac2\n",
        "  - AC2 | also works | TBD\n",
        "  - AC2 | also works | /\n",
        "  - AC2 | also works | https://example.com/a\n",
        "  - AC2 | also works | pytest tests/acceptance/test_a.py\n",
        "  - AC2 | also works | ../outside/test_demo.py::test_ok\n",
    ],
)
def test_criterion_without_a_test_fails(plan: Plan, line: str) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", acceptance=_ac(1, "1.1.1") + line)
    res = plan.validate()
    assert res.returncode == 1, res.stdout
    assert any("1.1.1" in f and "test" in f for f in _lines(res.stdout, "FAIL")), res.stdout


def test_root_level_test_file_is_a_test_path(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", acceptance="  - AC1 | works | test_demo.py::test_ok\n")
    assert plan.validate().returncode == 0


def test_spec_without_criteria_fails(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", acceptance="")
    res = plan.validate()
    assert res.returncode == 1, res.stdout
    assert any("1.1.1" in f and "acceptance" in f for f in _lines(res.stdout, "FAIL"))


# ── ## Context paths ─────────────────────────────────────────────────────────


def test_missing_context_path_fails(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    (plan.root / "src/app").mkdir(parents=True)
    (plan.root / "src/app/user.py").write_text("")
    body = (
        "\n## Context\n"
        "- src/app/user.py::User holds the entity; follow its style.\n"
        "- `src/app/` the package.\n"
        "- see `src/app/ghost.py:12` and `docs/nowhere.md`.\n"
        "- the e.g. word, a `user.email` attribute and https://x.org/a/b are not paths.\n"
        "\n## Out of scope\n- src/app/later.py is a later subtask.\n"
    )
    _write(plan, "1.1.1", body=body)
    res = plan.validate()
    assert res.returncode == 1, res.stdout
    fails = _lines(res.stdout, "FAIL")
    assert any("src/app/ghost.py" in f for f in fails), res.stdout
    assert any("docs/nowhere.md" in f for f in fails), res.stdout
    for ok in ("src/app/user.py", "later.py", "x.org", "user.email", "e.g"):
        assert not any(ok in f for f in fails), (ok, res.stdout)


def test_context_path_another_subtask_creates_is_fine(plan: Plan) -> None:
    """At the kickoff, 1.1.2 may read what 1.1.1 will create (declared in its files:)."""
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", files=("src/app/domain/email.py",))
    body = "\n## Context\n- `src/app/domain/email.py` (from 1.1.1)\n- `src/app/domain/`\n"
    _write(plan, "1.1.2", depends="1.1.1", body=body)
    res = plan.validate()
    assert res.returncode == 0, res.stdout
    assert "Context" not in res.stdout, res.stdout


def test_context_path_outside_the_project_fails(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", body="\n## Context\n- ../elsewhere/x.py is the sibling repo\n")
    fails = _lines(plan.validate().stdout, "FAIL")
    assert any("../elsewhere/x.py" in f and "outside" in f for f in fails)


def test_context_reads_links_and_later_words_but_not_routes_or_code(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    body = (
        "\n## Context\n"
        "- [guide](docs/absent-guide.md) and [site](https://x.org/a.md)\n"
        "- See docs/absent-notes.md for the format.\n"
        "- The endpoint `/v1/users` and `a/b` in `x = a/b`; input/output and and/or.\n"
    )
    _write(plan, "1.1.1", body=body)
    fails = _lines(plan.validate().stdout, "FAIL")
    assert any("docs/absent-guide.md" in f for f in fails)
    assert any("docs/absent-notes.md" in f for f in fails)
    for ok in ("/v1/users", "a/b", "x.org", "input/output", "and/or"):
        assert not any(ok in f for f in fails), (ok, fails)


def test_context_link_fragments_other_languages_and_wrapped_prose(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    body = (
        "\n## Context\n"
        "- [guide](docs/absent-a.md#intro) and [source](src/absent.rs)\n"
        "- See (docs/absent-b.md).\n"
    )
    _write(plan, "1.1.1", body=body)
    fails = "\n".join(_lines(plan.validate().stdout, "FAIL"))
    for missing in ("docs/absent-a.md", "src/absent.rs", "docs/absent-b.md"):
        assert missing in fails, (missing, fails)
    assert "#intro" not in fails


def test_context_links_with_schemes_titles_and_absolute_targets(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    body = (
        "\n## Context\n"
        '- [contact](mailto:team@example.com) and [module](src/module.ex "Title")\n'
        "- [tmp](/tmp/test.rs) and the src/component.svelte view\n"
    )
    _write(plan, "1.1.1", body=body)
    fails = "\n".join(_lines(plan.validate().stdout, "FAIL"))
    assert "mailto" not in fails and "team@example.com" not in fails
    assert "src/module.ex" in fails and "src/component.svelte" in fails
    assert "/tmp/test.rs is outside the project" in fails


def test_seal_entry_that_is_no_digest_counts_as_unsealed(tmp_path: Path) -> None:
    spec = "docs/plan/phase-01-p01/1.1.1-s.md"
    (tmp_path / "progress").mkdir()
    manifest = tmp_path / "progress/plan_task_1.1.sha256"
    leaf = {"id": "1.1.1", "status": "pending", "phase": "01", "issue": "", "spec": spec}
    manifest.write_text(f"garbage  {spec}\n")
    assert _plan_lint._Run(tmp_path, [leaf]).sealed("1.1.1") is False
    manifest.write_text(f"{'a' * 64}  {spec}\n")
    assert _plan_lint._Run(tmp_path, [leaf]).sealed("1.1.1") is True


def test_unreadable_seal_counts_as_unsealed(tmp_path: Path) -> None:
    """_Run.sealed fails closed on a malformed manifest instead of raising (validate
    still stops earlier in _review_risk on it: a pre-existing traceback)."""
    spec = "docs/plan/phase-01-p01/1.1.1-s.md"
    (tmp_path / "progress").mkdir()
    (tmp_path / "progress/plan_task_1.1.sha256").write_text("garbage\n")
    leaf = {"id": "1.1.1", "status": "pending", "phase": "01", "issue": "", "spec": spec}
    run = _plan_lint._Run(tmp_path, [leaf])
    assert run.sealed("1.1.1") is False


def test_context_path_only_its_own_files_or_a_done_subtask_declare_fails(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", status="done", files=("src/app/gone.py",))
    body = "\n## Context\n- `src/app/mine.py`\n- `src/app/gone.py`\n"
    _write(plan, "1.1.2", files=("src/app/mine.py",), body=body)
    fails = _lines(plan.validate().stdout, "FAIL")
    assert any("src/app/mine.py" in f for f in fails)
    assert any("src/app/gone.py" in f for f in fails)


# ── exemptions and severity ──────────────────────────────────────────────────


@pytest.mark.parametrize("status", ["done", "baseline"])
def test_done_and_baseline_specs_are_exempt(plan: Plan, status: str) -> None:
    _task_flow(plan, "1.1")
    _write(
        plan,
        "1.1.1",
        status=status,
        depends="1.1.1",
        acceptance="  - AC1 | no test\n",
        body="\n## Context\n- src/app/ghost.py\n",
    )
    res = plan.validate()
    for word in ("cycle", "ghost.py", "without a test"):
        assert word not in res.stdout, res.stdout


def test_sealed_spec_problems_only_warn(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", acceptance=_ac(1, "1.1.1") + "  - AC2 | no test\n")
    _write(plan, "1.1.2", body="\n## Context\n- src/app/ghost.py\n")
    _approve_task(plan, "1.1")
    res = plan.validate()
    assert res.returncode == 0, res.stdout
    warns = _lines(res.stdout, "WARN")
    assert any("1.1.1" in w and "test" in w for w in warns), res.stdout
    assert any("src/app/ghost.py" in w for w in warns), res.stdout
    ready = _task_ready(plan)
    assert "ghost.py" not in "\n".join(_lines(ready.stdout, "FAIL"))


def test_clean_kickoff_is_silent(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    (plan.root / "src/app").mkdir(parents=True)
    _write(plan, "1.1.1", body="\n## Context\n- `src/app/`\n\n## Assumptions\n- None.\n")
    _write(plan, "1.1.2", depends="1.1.1")
    res = plan.validate()
    assert res.returncode == 0, res.stdout
    assert "WARN" not in res.stdout, res.stdout
    ready = _task_ready(plan)
    assert ready.returncode == 0, ready.stdout


def test_issue_ready_checks_its_specs(plan: Plan) -> None:
    plan.issue(7).isub("ISS-7.1").isub("ISS-7.2").sync()
    folder = next(p for p in (plan.root / "docs/plan/issues").glob("ISS-7-*") if p.is_dir())
    spec = folder / "ISS-7.2-s.md"
    spec.write_text(spec.read_text().replace("- depends: none", "- depends: ISS-7.2"))
    assert plan.run_py("sync_plan.py").returncode == 0
    res = plan.run_py("_harness.py", "issue-ready", "ISS-7")
    assert res.returncode == 1
    assert "cycle" in res.stdout and "ISS-7.2" in res.stdout


def test_phase_ready_checks_a_phase_broken_down_whole(plan: Plan) -> None:
    plan.phase("01", "1.1").sub("1.1.1", depends="1.1.1").approve_roadmap().sync()
    res = plan.run_py("_harness.py", "phase-ready", "01")
    assert res.returncode == 1
    assert "cycle" in res.stdout


# ── spec budget (always WARN) ────────────────────────────────────────────────


def test_spec_over_10_kb_warns(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", body="\n## Notes\n" + ("x" * 100 + "\n") * 110)
    res = plan.validate()
    assert res.returncode == 0, res.stdout
    assert any("1.1.1" in w and "KB" in w for w in _lines(res.stdout, "WARN")), res.stdout


def test_more_than_8_criteria_warns_and_8_is_silent(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", acceptance="".join(_ac(n, "1.1.1") for n in range(1, 10)))
    _write(plan, "1.1.2", acceptance="".join(_ac(n, "1.1.2") for n in range(1, 9)))
    res = plan.validate()
    assert res.returncode == 0, res.stdout
    warns = _lines(res.stdout, "WARN")
    assert any("1.1.1" in w and "9 criteria" in w for w in warns), res.stdout
    assert not any("1.1.2" in w for w in warns), res.stdout


@pytest.mark.parametrize(
    "heading",
    ["## Re-plan after round 3", "## Kickoff decisions", "## Decision log", "## History"],
)
def test_decision_or_replan_history_in_the_spec_warns(plan: Plan, heading: str) -> None:
    _task_flow(plan, "1.1")
    _write(plan, "1.1.1", body=f"\n{heading}\n- round 2: the user chose X.\n")
    res = plan.validate()
    assert res.returncode == 0, res.stdout
    assert any("1.1.1" in w and heading[3:] in w for w in _lines(res.stdout, "WARN"))


def test_budget_ignores_done_specs(plan: Plan) -> None:
    _task_flow(plan, "1.1")
    _write(
        plan,
        "1.1.1",
        status="done",
        acceptance="".join(_ac(n, "1.1.1") for n in range(1, 12)),
        body="\n## Re-plan after round 3\nx\n",
    )
    assert "WARN" not in plan.validate().stdout


# ── claude-planner: checklist, budget, no harness reads ──────────────────────


def _planner() -> str:
    return (TOOLKIT / "agents" / "claude-planner.md").read_text(encoding="utf-8")


def test_claude_planner_never_reads_the_harness_or_codex_roles() -> None:
    text = _planner()
    assert "Never read `harness/` or `.claude/codex/`" in text


def test_claude_planner_states_the_budget_and_the_checklist() -> None:
    text = _planner()
    for needle in ("10 KB", "8 criteria", "Re-plan", "cycle", "shared", "## Context"):
        assert needle in text, needle
