"""Deadlock between a task re-gate and a pending repair (fly-in 3.4.12, 3.4.17).

A done subtask turned sealed oracles of other done subtasks red. The subtask that repairs
them is new and pending: its spec declares them in `migrates:`. It cannot start without
TASK_APPROVED, and the re-gate of its task stayed red because of the very tests it repairs:
T held only what the in-progress subtask explains.

Now the task re-gate also leaves out of its third run the files that a pending subtask of
the task under review declares in `migrates:`, and only those: sealed oracles of done
subtasks, byte for byte as sealed, with no test configuration changed. The rest of the suite
must be green, and the reviewer ties each failure to the spec.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import TOOLKIT, Plan
from i0_projects import Installed, install_project
from test_regate_coupled_125 import PHASE_DIR, PHASE_FILE, PHASE_MD, STACK, _approve
from test_regate_deadlock import _commit, _prompt, _sh, _verdict, _write
from test_regate_inflight import THIRD, _second_log, _third

BROKEN = "tests/acceptance/test_1.1.1.py"
OTHER = "tests/acceptance/test_1.1.2.py"
SPECS = "docs/plan/phase-01-p01"
BODY = "def test_ac1_works() -> None:\n    assert 1\n"

Result = subprocess.CompletedProcess[str]


# ── which files the re-gate may leave out (_expect_red.py pending) ───────────


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=root, check=True, capture_output=True, text=True,
    )  # fmt: skip


def _ok(res: Result) -> Result:
    assert res.returncode == 0, res.stdout + res.stderr
    return res


def _oracle(plan: Plan, sid: str) -> None:
    path = plan.root / f"tests/acceptance/test_{sid}.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(BODY)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    rel = path.relative_to(plan.root).as_posix()
    (plan.root / f"progress/acceptance_{sid}.sha256").write_text(f"{digest}  {rel}\n")


def _declare(plan: Plan, sid: str, *entries: str, key: str = "migrates") -> Result:
    spec = plan.root / SPECS / f"{sid}-s.md"
    listed = "".join(f"  - {e}\n" for e in entries)
    text = spec.read_text().replace("- acceptance:", f"- {key}:\n{listed}- acceptance:")
    spec.write_text(text)
    return plan.run_py("sync_plan.py")


def _stuck_plan(plan: Plan, *entries: str, status: str = "pending") -> Plan:
    """1.1.1 and 1.1.2 done and sealed; 1.1.3 declares `entries` in `migrates:`."""
    plan.phase("01", "1.1", "1.2").sub("1.1.1", "done").sub("1.1.2", "done")
    plan.sub("1.1.3", status, "1.1.2").sub("1.2.1", "pending", "1.1.3")
    plan.approve_roadmap().approve_phase("01").sync()
    _oracle(plan, "1.1.1")
    _oracle(plan, "1.1.2")
    _ok(_declare(plan, "1.1.3", *(entries or (BROKEN,))))
    (plan.root / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    _git(plan.root, "init", "-q")
    _git(plan.root, "add", "-A")
    _git(plan.root, "commit", "-qm", "base")
    return plan


def _save(plan: Plan) -> None:
    """In the last commit: what is wrong is the seal, not a tree that differs from HEAD."""
    _git(plan.root, "add", "-A")
    _git(plan.root, "commit", "-qm", "later")


def _pending(plan: Plan, task: str = "1.1") -> list[str]:
    return _ok(plan.run_py("_expect_red.py", "pending", task)).stdout.split()


def _m(*files: str) -> list[str]:
    return [f"migrates:{rel}" for rel in files]


def test_the_migrates_of_a_pending_subtask_are_left_out(plan: Plan) -> None:
    assert _pending(_stuck_plan(plan)) == _m(BROKEN)


def test_several_pending_subtasks_add_up(plan: Plan) -> None:
    _stuck_plan(plan, BROKEN)
    plan.root.joinpath(SPECS, "1.1.4-s.md").write_text(
        (plan.root / SPECS / "1.1.3-s.md").read_text().replace("1.1.3", "1.1.4")
        .replace(BROKEN, OTHER).replace("m113", "m114")
    )  # fmt: skip
    _ok(plan.run_py("sync_plan.py"))
    assert _pending(plan) == _m(BROKEN, OTHER)


def test_the_specs_of_another_task_add_nothing(plan: Plan) -> None:
    """The gate does not review them."""
    _stuck_plan(plan)
    assert _pending(plan, "1.2") == []


@pytest.mark.parametrize("status", ["blocked", "done", "baseline"])
def test_a_subtask_neither_pending_nor_in_progress_does_not_count(plan: Plan, status: str) -> None:
    assert _pending(_stuck_plan(plan, status=status)) == []


def test_an_oracle_changed_since_its_seal_stays_in(plan: Plan) -> None:
    _stuck_plan(plan, BROKEN, OTHER)
    (plan.root / BROKEN).write_text(BODY + "# one byte more\n")
    _save(plan)
    res = _ok(plan.run_py("_expect_red.py", "pending", "1.1"))
    assert res.stdout.split() == _m(OTHER)
    assert f"{BROKEN} no longer matches its seal" in res.stderr


def test_an_unsealed_or_missing_file_stays_in(plan: Plan) -> None:
    free, missing = "tests/acceptance/test_9.9.9.py", "tests/acceptance/test_8.8.8.py"
    _stuck_plan(plan, free, missing)
    (plan.root / free).write_text(BODY)
    _save(plan)
    res = _ok(plan.run_py("_expect_red.py", "pending", "1.1"))
    assert res.stdout == ""
    assert f"{free} is not sealed" in res.stderr and f"{missing} does not exist" in res.stderr


def test_an_oracle_of_a_subtask_that_is_not_done_stays_in(plan: Plan) -> None:
    own = "tests/acceptance/test_1.2.1.py"
    _stuck_plan(plan, BROKEN, own)
    _oracle(plan, "1.2.1")
    _save(plan)
    res = _ok(plan.run_py("_expect_red.py", "pending", "1.1"))
    assert res.stdout.split() == _m(BROKEN)
    assert f"{own} is sealed by 1.2.1, which is not done" in res.stderr


def test_a_link_stays_in(plan: Plan) -> None:
    _stuck_plan(plan)
    real = plan.root / "tests/real.py"
    (plan.root / BROKEN).rename(real)
    (plan.root / BROKEN).symlink_to(real)
    _save(plan)
    res = _ok(plan.run_py("_expect_red.py", "pending", "1.1"))
    assert res.stdout == "" and f"{BROKEN} is a link" in res.stderr


@pytest.mark.parametrize(
    "name",
    ["pyproject.toml", "tests/conftest.py", ".pytest.ini", "pytest.toml", ".pytest.toml"],
)
def test_a_changed_test_configuration_leaves_nothing_out(plan: Plan, name: str) -> None:
    _stuck_plan(plan)
    (plan.root / name).write_text("# changed\n")
    res = _ok(plan.run_py("_expect_red.py", "pending", "1.1"))
    assert res.stdout == "" and name in res.stderr


def _drifted(plan: Plan, rel: str) -> None:
    res = _ok(plan.run_py("_expect_red.py", "pending", "1.1"))
    assert res.stdout == "" and f"{rel}: differs from the last commit" in res.stderr


@pytest.mark.parametrize("change", ["edited", "deleted", "hidden"])
@pytest.mark.parametrize("rel", ["tools/tests.inc", "tests/selection.py", "src/app/m111.py"])
def test_a_tree_that_is_not_the_last_commit_leaves_nothing_out(
    plan: Plan, rel: str, change: str
) -> None:
    """An included makefile, a pytest plugin, a helper: any of them can drop a red test."""
    path = plan.root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("KEEP = 1\n")
    _stuck_plan(plan)
    assert _pending(plan) == _m(BROKEN)
    if change == "hidden":
        _git(plan.root, "update-index", "--assume-unchanged", rel)
    path.write_text("KEEP = 0\n")
    if change == "deleted":
        path.unlink()
    _drifted(plan, rel)


@pytest.mark.parametrize(
    "rel",
    ["tests/unit/test_new.py", "tests/plugin.py", "notes.txt", "docs/selection.py",
     "progress/selection.py"],
)  # fmt: skip
def test_a_new_file_leaves_nothing_out(plan: Plan, rel: str) -> None:
    _stuck_plan(plan)
    (plan.root / rel).parent.mkdir(parents=True, exist_ok=True)
    (plan.root / rel).write_text("x = 1\n")
    _drifted(plan, rel)


@pytest.mark.parametrize("rel", ["tests/local.py", "local.py"])
def test_an_ignored_python_file_leaves_nothing_out(plan: Plan, rel: str) -> None:
    (plan.root / ".gitignore").write_text("local.py\n.venv/\n")
    _stuck_plan(plan)
    (plan.root / ".venv/lib").mkdir(parents=True)
    (plan.root / ".venv/lib/x.py").write_text("x = 1\n")
    assert _pending(plan) == _m(BROKEN)
    (plan.root / rel).write_text("x = 1\n")
    _drifted(plan, rel)


IGNORED = (
    "local.*\nlocal\nbuild/\n*.o\n*.a\n*.d\n*.bin\n/tests/unit/test_x\n.venv/\nnode_modules/\n"
)


def _ignoring(plan: Plan, makefile: str = "templates-c/Makefile") -> Plan:
    (plan.root / ".gitignore").write_text(IGNORED)
    (plan.root / "Makefile").write_text((TOOLKIT / makefile).read_text())
    return _stuck_plan(plan)


def _new(plan: Plan, rel: str) -> None:
    (plan.root / rel).parent.mkdir(parents=True, exist_ok=True)
    (plan.root / rel).write_text("\n")


@pytest.mark.parametrize(
    "rel",
    ["src/local.c", "include/local.h", "tests/local.c", "srcs/local.c", "local.h",
     "src/build/version.h", "src/local.inc", "src/local.def", "src/local.s", "src/local.S",
     "src/node_modules/x.c", "tests/.venv/test_x.c"],
)  # fmt: skip
def test_an_ignored_c_source_leaves_nothing_out(plan: Plan, rel: str) -> None:
    """The C Makefile compiles every .c under src/ and tests/, whatever git ignores."""
    _ignoring(plan)
    assert _pending(plan) == _m(BROKEN)
    _new(plan, rel)
    _drifted(plan, rel)


def test_the_products_of_a_c_build_are_not_a_change(plan: Plan) -> None:
    """Nor are the headers that a virtual environment brings (greenlet.h, for one)."""
    _ignoring(plan)
    for rel in ("src/greet.o", "src/greet.d", "build/libdemo.a", "tests/unit/test_x.bin",
                "tests/unit/test_x", ".venv/include/greenlet.h", "backend/.venv/include/x.h",
                "node_modules/x/binding.c"):  # fmt: skip
        _new(plan, rel)
    assert _pending(plan) == _m(BROKEN)


def test_an_environment_inside_the_tests_of_a_python_project_is_no_change(plan: Plan) -> None:
    """Only the C Makefile compiles what is there."""
    _ignoring(plan, "templates/Makefile")
    _new(plan, "tests/.venv/include/greenlet.h")
    (plan.root / "tests/.venv/lib64").symlink_to("include")
    assert _pending(plan) == _m(BROKEN)


@pytest.mark.parametrize("rel", ["src/local", "local", "vendor/local", "src/node_modules"])
def test_an_ignored_nested_repository_leaves_nothing_out(plan: Plan, rel: str) -> None:
    """git names the repository, never the sources in it."""
    _ignoring(plan)
    _new(plan, f"{rel}/x.h")
    _git(plan.root / rel, "init", "-q")
    _drifted(plan, f"{rel}/")


@pytest.mark.parametrize(
    "rel", ["include/local.d", "vendor/local", "local", "src/.venv/local", ".claude/local"]
)
def test_an_ignored_link_to_a_directory_leaves_nothing_out(plan: Plan, rel: str) -> None:
    """Nor the headers behind a link, which any `#include "../vendor/local/x.h"` reads."""
    _ignoring(plan)
    (plan.root / rel).parent.mkdir(parents=True, exist_ok=True)
    (plan.root / rel).symlink_to(plan.root / "docs")
    _drifted(plan, rel)


HARNESS_LINKS = {
    ".harness/toolkit": ".", ".claude/agents": "agents", ".claude/codex": "codex",
    ".claude/skills/docs": "skills/docs",
}  # fmt: skip


def _harness_links(plan: Plan, **swapped: Path) -> None:
    """Machine-local (install.sh), or ignored by a project that does not commit them."""
    _ignoring(plan)
    (plan.root / ".git/info/exclude").write_text(".harness/\n.claude/\n")
    for rel, target in HARNESS_LINKS.items():
        link = plan.root / rel
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(swapped.get(link.name, TOOLKIT / target))


def test_the_links_of_the_harness_are_no_change(plan: Plan) -> None:
    _harness_links(plan)
    (plan.root / ".venv").mkdir()
    (plan.root / ".venv/lib64").symlink_to(plan.root / "docs")
    assert _pending(plan) == _m(BROKEN)


def test_a_harness_link_to_another_place_leaves_nothing_out(plan: Plan) -> None:
    _harness_links(plan, agents=plan.root / "docs")
    _drifted(plan, ".claude/agents")


def test_a_task_with_no_repair_says_nothing_of_the_tree(plan: Plan) -> None:
    _stuck_plan(plan)
    (plan.root / "stray.txt").write_text("x\n")
    res = _ok(plan.run_py("_expect_red.py", "pending", "1.2"))
    assert res.stdout == res.stderr == ""


def test_the_plan_and_the_notes_may_change(plan: Plan) -> None:
    _stuck_plan(plan)
    for rel in ("docs/plan/x.md", "progress/current.md", "changelog.d/1.1.md", "CLAUDE.md"):
        (plan.root / rel).parent.mkdir(exist_ok=True)
        (plan.root / rel).write_text("x\n")
    assert _pending(plan) == _m(BROKEN)


def test_the_work_of_the_open_subtask_may_change(plan: Plan) -> None:
    """Its declared files and the tests it writes, never a shared helper."""
    _stuck_plan(plan)
    spec = plan.root / SPECS / "1.2.1-s.md"
    spec.write_text(spec.read_text().replace("status: pending", "status: in_progress"))
    _ok(plan.run_py("sync_plan.py"))
    plan.verdict("plan_review_1.2.1.md", "PLAN_APPROVED")
    for rel in ("src/app/m121.py", "tests/unit/test_m121.py", "tests/acceptance/test_1.2.1.py"):
        (plan.root / rel).parent.mkdir(parents=True, exist_ok=True)
        (plan.root / rel).write_text("x = 1\n")
    assert _pending(plan) == _m(BROKEN)
    (plan.root / "tests/support").mkdir()
    (plan.root / "tests/support/test_helper.py").write_text("x = 1\n")
    _drifted(plan, "tests/support/test_helper.py")


def test_without_git_nothing_is_left_out(plan: Plan) -> None:
    _stuck_plan(plan)
    (plan.root / ".git").rename(plan.root / "gone")
    assert _pending(plan) == []


@pytest.mark.parametrize("task", ["", "1", "1.1.3", "ISS-1", "leaf"])
def test_a_malformed_task_is_refused(plan: Plan, task: str) -> None:
    _stuck_plan(plan)
    assert plan.run_py("_expect_red.py", "pending", task).returncode == 2


def test_the_other_scopes_do_not_change(plan: Plan) -> None:
    """The phase, roadmap and stack re-gates do not review these specs one by one."""
    _stuck_plan(plan)
    assert _ok(plan.run_py("_expect_red.py", "leaf")).stdout == ""


# ── reruns: the sealed tests that run a migrated one in a child process ──────


def test_the_reruns_are_left_out_with_their_migrates(plan: Plan) -> None:
    _ok(_declare(_stuck_plan(plan), "1.1.3", OTHER, key="reruns"))
    assert _pending(plan) == [f"migrates:{BROKEN}", f"reruns:{OTHER}"]


def test_a_changed_rerun_stays_in(plan: Plan) -> None:
    _ok(_declare(_stuck_plan(plan), "1.1.3", OTHER, key="reruns"))
    (plan.root / OTHER).write_text(BODY + "# more\n")
    _save(plan)
    res = _ok(plan.run_py("_expect_red.py", "pending", "1.1"))
    assert res.stdout.split() == _m(BROKEN)
    assert f"reruns: entry {OTHER} no longer matches its seal" in res.stderr


def test_a_file_two_pending_specs_declare_differently_stays_in(plan: Plan) -> None:
    """1.1.3 says OTHER does not change and 1.1.4 rewrites it: no one cause of its failure."""
    _ok(_declare(_stuck_plan(plan), "1.1.3", OTHER, key="reruns"))
    text = (plan.root / SPECS / "1.1.3-s.md").read_text().replace("1.1.3", "1.1.4")
    text = text.replace(f"- reruns:\n  - {OTHER}\n", "").replace(BROKEN, OTHER)
    (plan.root / SPECS / "1.1.4-s.md").write_text(text)
    _ok(plan.run_py("sync_plan.py"))
    res = _ok(plan.run_py("_expect_red.py", "pending", "1.1"))
    assert res.stdout.split() == _m(BROKEN)
    assert f"{OTHER} is in migrates: and in reruns: of two subtasks" in res.stderr


def test_reruns_need_every_migrates_of_their_spec(plan: Plan) -> None:
    _ok(_declare(_stuck_plan(plan), "1.1.3", OTHER, key="reruns"))
    (plan.root / BROKEN).write_text(BODY + "# more\n")
    _save(plan)
    res = _ok(plan.run_py("_expect_red.py", "pending", "1.1"))
    assert res.stdout == "" and "1.1.3: reruns: stays in" in res.stderr


@pytest.mark.parametrize(
    ("entry", "error"),
    [("tests/unit/test_x.py", "not an acceptance test path"), (BROKEN, "is in migrates: too")],
)
def test_a_wrong_rerun_is_refused(plan: Plan, entry: str, error: str) -> None:
    res = _declare(_stuck_plan(plan), "1.1.3", entry, key="reruns")
    assert res.returncode != 0 and error in res.stdout + res.stderr


@pytest.mark.parametrize(
    "lines",
    [f"- reruns: {OTHER}\n", f"- reruns:\n- reruns: {OTHER}\n",
     f"- reruns: {OTHER}\n- reruns:\n  - {OTHER}\n"],
)  # fmt: skip
def test_reruns_out_of_one_list_are_refused(plan: Plan, lines: str) -> None:
    """Some path would be lost in silence, and the code gate would never run it."""
    _stuck_plan(plan)
    spec = plan.root / SPECS / "1.1.3-s.md"
    spec.write_text(spec.read_text().replace("- acceptance:", f"{lines}- acceptance:"))
    res = plan.run_py("sync_plan.py")
    assert res.returncode != 0 and "reruns: goes once" in res.stdout + res.stderr


def _started(plan: Plan) -> Path:
    """Task 1.1 approved with the `reruns:`, and 1.1.3 started: its spec."""
    _ok(_declare(_stuck_plan(plan), "1.1.3", OTHER, key="reruns"))
    plan.verdict("task_review_1.1.md", "TASK_APPROVED")
    _ok(plan.run_py("_guard.py", "seal", "task", "1.1"))
    spec = plan.root / SPECS / "1.1.3-s.md"
    spec.write_text(spec.read_text().replace("status: pending", "status: in_progress"))
    _ok(plan.run_py("sync_plan.py"))
    return spec


def test_the_task_gate_freezes_the_reruns(plan: Plan) -> None:
    _started(plan)
    snapshot = json.loads((plan.root / "progress/task_migrations_1.1.json").read_text())
    assert snapshot == {"1.1.3": [BROKEN], "reruns": {"1.1.3": [OTHER]}}
    _ok(plan.run_py("_migrate_replan.py", "ready", "1.1.3"))


@pytest.mark.parametrize("gate", ["ready", "seal"])
def test_reruns_dropped_after_the_task_gate_are_refused(plan: Plan, gate: str) -> None:
    """The spec is open until its plan gate approves; the code gate would not run them."""
    spec = _started(plan)
    spec.write_text(spec.read_text().replace(f"- reruns:\n  - {OTHER}\n", ""))
    _ok(plan.run_py("sync_plan.py"))
    if gate == "ready":
        res = plan.run_py("_migrate_replan.py", "ready", "1.1.3")
    else:
        (plan.root / "tests/acceptance/test_1.1.3.py").write_text(BODY)
        (plan.root / BROKEN).write_text(BODY + "# repaired\n")
        plan.verdict("plan_review_1.1.3.md", "PLAN_APPROVED")
        res = plan.run_py("_guard.py", "seal", "1.1.3")
    assert res.returncode != 0
    assert "1.1.3: reruns: differs from the list approved" in res.stdout + res.stderr


def test_a_snapshot_without_reruns_keeps_its_format(plan: Plan) -> None:
    _stuck_plan(plan)
    plan.verdict("task_review_1.1.md", "TASK_APPROVED")
    _ok(plan.run_py("_guard.py", "seal", "task", "1.1"))
    text = (plan.root / "progress/task_migrations_1.1.json").read_text()
    assert text == json.dumps({"1.1.3": [BROKEN]}, indent=2) + "\n"


def test_reruns_without_migrates_are_refused(plan: Plan) -> None:
    res = _declare(_stuck_plan(plan), "1.2.1", OTHER, key="reruns")
    assert res.returncode != 0 and "reruns: without migrates:" in res.stdout + res.stderr


def test_an_issue_has_no_reruns(plan: Plan) -> None:
    plan.issue(7).isub("ISS-7.1").sync()
    spec = plan.root / "docs/plan/issues/ISS-7-i7/ISS-7.1-s.md"
    lists = f"- migrates:\n  - {BROKEN}\n- reruns:\n  - {OTHER}\n- acceptance:"
    spec.write_text(spec.read_text().replace("- acceptance:", lists))
    res = plan.run_py("sync_plan.py")
    assert res.returncode != 0 and "only for the subtasks of a task" in res.stdout + res.stderr


def test_the_plan_without_reruns_keeps_its_output(plan: Plan) -> None:
    assert '"reruns"' not in (_stuck_plan(plan).root / "feature_list.json").read_text()


# ── the rule the reviewer and the leader read ────────────────────────────────


def _flat(rel: str) -> str:
    return " ".join((TOOLKIT / rel).read_text(encoding="utf-8").split())


def test_the_regate_rules_name_the_exception() -> None:
    assert "pending `migrates:`" in _flat("codex/regate-rules.md")


def test_the_workflow_documents_the_exception() -> None:
    text = _flat("lib/WORKFLOW.md")
    assert "a **pending or in-progress** subtask of that task declares in `migrates:`" in text


# ── e2e: the real gate on an installed throwaway project ─────────────────────

GREET = "src/demo/greet.py"
ORACLE1 = (
    "from demo.greet import greet\n\n\ndef test_ac1() -> None:\n"
    '    """AC1: works."""\n    assert greet() == "{word}"\n'
)
# As 3.3.23 and 3.3.30 of fly-in: an oracle that runs the broken one in a child process,
# without the options of the run that started it.
RERUN = (
    "import os\nimport subprocess\nimport sys\n\n\ndef test_ac1() -> None:\n"
    '    """AC1: works."""\n'
    '    env = {k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS"}\n'
    f'    cmd = [sys.executable, "-m", "pytest", "-q", "{BROKEN}"]\n'
    "    res = subprocess.run(cmd, env=env, check=False)  # noqa: S603\n"
    "    assert res.returncode == 0\n"
)
GOOD = 'def test_ac1() -> None:\n    """AC1: works."""\n    assert True\n'
REFERENCE = (
    "---\nid: {sid}\ndate: 2026-12-31\nalias: s\ntags: [t]\n---\n"
    "<!-- section: concept -->\n<!-- section: planning -->\n<!-- section: execution -->\n"
    "<!-- section: problems -->\n<!-- section: files -->\n"
)


def _spec(sid: str, status: str, depends: str, extra: str = "") -> str:
    slug = sid.replace(".", "")
    return (
        f"# {sid} Sub {sid}\n- status: {status}\n- layer: domain\n- depends: {depends}\n"
        f"- files:\n  - src/demo/m{slug}.py\n{extra}"
        f"- acceptance:\n  - AC1 | works | tests/acceptance/test_{sid}.py::test_ac1\n"
    )


def _stuck(tmp: Path, second: str = GOOD, lists: str = "") -> Installed:
    """Task 1.1 approved with 1.1.1 and 1.1.2 done, and the oracle of 1.1.1 red since 1.1.2;
    then 1.1.3 is added, pending, and declares that oracle in `migrates:`."""
    project = install_project(tmp, "python")
    _write(project, "docs/stack.md", STACK)
    _approve(project, "stack_review.md", "STACK_APPROVED", "stack")
    _write(project, "docs/plan/PLAN.md", "# Project plan\n\n## Vision\nA demo.\n")
    _write(project, PHASE_FILE, PHASE_MD)
    _sh(project, "make", "-s", "plan")
    _approve(project, "roadmap_review.md", "ROADMAP_APPROVED", "roadmap")
    _approve(project, "phase_review_01.md", "PHASE_APPROVED", "phase", "01")
    _write(project, f"{PHASE_DIR}/1.1.1-a.md", _spec("1.1.1", "done", "none"))
    _write(project, f"{PHASE_DIR}/1.1.2-b.md", _spec("1.1.2", "done", "1.1.1"))
    _sh(project, "make", "-s", "plan")
    _approve(project, "task_review_1.1.md", "TASK_APPROVED", "task", "1.1")
    _sh(project, "git", "checkout", "-qb", "feat/1.1")
    _write(project, GREET, 'def greet() -> str:\n    return "hi"\n')
    _write(project, BROKEN, ORACLE1.format(word="hello"))
    _write(project, OTHER, second)
    for sid in ("1.1.1", "1.1.2"):
        _verdict(project, f"review_{sid}.md", "APPROVED")
        _write(project, f"docs/reference/{sid}-s.md", REFERENCE.format(sid=sid))
        _approve(project, f"plan_review_{sid}.md", "PLAN_APPROVED", sid)
    _commit(project, "1.1.2 done")
    migrates = f"- migrates:\n  - {BROKEN}\n{lists}"
    _write(project, f"{PHASE_DIR}/1.1.3-c.md", _spec("1.1.3", "pending", "1.1.2", migrates))
    _sh(project, "make", "-s", "plan")
    return project


@pytest.mark.e2e
def test_the_task_gate_gets_a_green_third_run(tmp_path: Path) -> None:
    prompt = _prompt(_stuck(tmp_path), tmp_path, "task", "1.1")
    rc2, log2 = _second_log(prompt)
    assert rc2 != 0 and f"FAILED {BROKEN}::test_ac1" in log2, log2
    tolerated, rc3, log3 = _third(prompt)
    assert tolerated == {BROKEN}
    assert rc3 == 0, log3
    flat = " ".join(prompt.split())
    assert f"pending `migrates:` of task 1.1: {BROKEN}" in flat
    assert "each failure of those files in the counterfactual run" in flat
    assert "that its log does not prove passed" in flat
    assert "that neither this rule nor the one above explains" in flat


@pytest.mark.e2e
def test_a_child_run_needs_its_reruns(tmp_path: Path) -> None:
    """Leaving out the migrated file does not turn green the test that runs it by name."""
    project = _stuck(tmp_path, RERUN)
    tolerated, rc3, log3 = _third(_prompt(project, tmp_path, "task", "1.1"))
    assert tolerated == {BROKEN}
    assert rc3 != 0 and f"FAILED {OTHER}::test_ac1" in log3, log3

    lists = f"- migrates:\n  - {BROKEN}\n- reruns:\n  - {OTHER}\n"
    spec = _spec("1.1.3", "pending", "1.1.2", lists)
    _write(project, f"{PHASE_DIR}/1.1.3-c.md", spec)
    _sh(project, "make", "-s", "plan")
    prompt = _prompt(project, tmp_path, "task", "1.1")
    tolerated, rc3, log3 = _third(prompt)
    assert tolerated == {BROKEN, OTHER}
    assert rc3 == 0, log3
    assert f"pending `reruns:`: {OTHER}" in " ".join(prompt.split())


@pytest.mark.e2e
def test_the_subtask_in_progress_keeps_its_own_exception(tmp_path: Path) -> None:
    """Both causes at once: the sealed oracle being built and the one a pending spec repairs."""
    project = _stuck(tmp_path)
    own = "tests/acceptance/test_1.1.4.py"
    _write(project, f"{PHASE_DIR}/1.1.4-d.md", _spec("1.1.4", "in_progress", "1.1.2"))
    _sh(project, "make", "-s", "plan")
    _write(project, own, ORACLE1.format(word="not built"))
    _approve(project, "plan_review_1.1.4.md", "PLAN_APPROVED", "1.1.4")
    prompt = _prompt(project, tmp_path, "task", "1.1")
    tolerated, rc3, log3 = _third(prompt)
    assert tolerated == {BROKEN, own}
    assert rc3 == 0, log3
    assert f"pending `migrates:` of task 1.1: {BROKEN} Files" in " ".join(prompt.split())


@pytest.mark.e2e
def test_any_other_red_test_keeps_the_third_run_red(tmp_path: Path) -> None:
    project = _stuck(tmp_path, ORACLE1.format(word="bye"))
    tolerated, rc3, log3 = _third(_prompt(project, tmp_path, "task", "1.1"))
    assert tolerated == {BROKEN}
    assert rc3 != 0 and f"FAILED {OTHER}::test_ac1" in log3, log3


@pytest.mark.e2e
def test_a_changed_configuration_gets_no_third_run(tmp_path: Path) -> None:
    project = _stuck(tmp_path)
    _write(project, "tests/conftest.py", "import os  # noqa: F401\n")
    prompt = _prompt(project, tmp_path, "task", "1.1")
    assert THIRD.search(prompt) is None, prompt


@pytest.mark.e2e
def test_an_oracle_changed_during_the_runs_voids_the_third(tmp_path: Path) -> None:
    project = _stuck(tmp_path)
    _write(project, "tests/test_meddler.py", (
        "import os\nfrom pathlib import Path\n\n\ndef test_meddles() -> None:\n"
        '    if os.environ.get("HARNESS_EXPECT_RED"):\n'
        f'        Path("{BROKEN}").write_text("# swapped\\n")\n'
    ))  # fmt: skip
    _commit(project, "a test that meddles")
    prompt = _prompt(project, tmp_path, "task", "1.1")
    assert (project.root / BROKEN).read_text() == "# swapped\n"  # precondition
    assert "the third run does not count" in " ".join(prompt.split())


@pytest.mark.e2e
def test_the_phase_gate_does_not_forgive_them(tmp_path: Path) -> None:
    project = _stuck(tmp_path)
    prompt = _prompt(project, tmp_path, "phase", "01")
    assert THIRD.search(prompt) is None, prompt


# ── e2e: the same gate on a C project ────────────────────────────────────────

C_STACK = STACK.replace("Python 3.12", "C11")
C_BROKEN = "tests/acceptance/test_1.1.1.c"
C_ORACLE = (
    '#include <assert.h>\n#include <string.h>\n#include "greet.h"\n\n'
    'int main(void)\n{{\n\tassert(strcmp(greet(), "{word}") == 0);\n\treturn (0);\n}}\n'
)


def _c_spec(sid: str, status: str, depends: str, extra: str = "") -> str:
    return _spec(sid, status, depends, extra).replace(".py", ".c")


def _c_stuck(tmp: Path) -> Installed:
    """As _stuck, in a C project whose .gitignore also names local.c and local.h."""
    project = install_project(tmp, "c")
    ignore = project.root / ".gitignore"
    ignore.write_text(ignore.read_text() + "local.c\nlocal.h\n")
    _write(project, "docs/stack.md", C_STACK)
    _approve(project, "stack_review.md", "STACK_APPROVED", "stack")
    _write(project, "docs/plan/PLAN.md", "# Project plan\n\n## Vision\nA demo.\n")
    _write(project, PHASE_FILE, PHASE_MD)
    _sh(project, "make", "-s", "plan")
    _approve(project, "roadmap_review.md", "ROADMAP_APPROVED", "roadmap")
    _approve(project, "phase_review_01.md", "PHASE_APPROVED", "phase", "01")
    _write(project, f"{PHASE_DIR}/1.1.1-a.md", _c_spec("1.1.1", "done", "none"))
    _write(project, f"{PHASE_DIR}/1.1.2-b.md", _c_spec("1.1.2", "done", "1.1.1"))
    _sh(project, "make", "-s", "plan")
    _approve(project, "task_review_1.1.md", "TASK_APPROVED", "task", "1.1")
    _sh(project, "git", "checkout", "-qb", "feat/1.1")
    _write(project, "include/greet.h", "#ifndef GREET_H\n# define GREET_H\n\n"
           "const char\t*greet(void);\n\n#endif\n")  # fmt: skip
    _write(project, "src/greet.c", '#include "greet.h"\n\n'
           'const char\t*greet(void)\n{\n\treturn ("hi");\n}\n')  # fmt: skip
    _write(project, C_BROKEN, C_ORACLE.format(word="hello"))
    _write(project, "tests/acceptance/test_1.1.2.c", C_ORACLE.format(word="hi"))
    for sid in ("1.1.1", "1.1.2"):
        _verdict(project, f"review_{sid}.md", "APPROVED")
        _write(project, f"docs/reference/{sid}-s.md", REFERENCE.format(sid=sid))
        _approve(project, f"plan_review_{sid}.md", "PLAN_APPROVED", sid)
    _commit(project, "1.1.2 done")
    migrates = f"- migrates:\n  - {C_BROKEN}\n"
    _write(project, f"{PHASE_DIR}/1.1.3-c.md", _c_spec("1.1.3", "pending", "1.1.2", migrates))
    _sh(project, "make", "-s", "plan")
    return project


@pytest.mark.e2e
@pytest.mark.skipif(shutil.which("gcc") is None, reason="needs gcc")
def test_a_c_project_forgives_only_without_ignored_sources(tmp_path: Path) -> None:
    """What the build leaves (.o, .bin) is no change; a source git ignores is one."""
    project = _c_stuck(tmp_path)
    prompt = _prompt(project, tmp_path, "task", "1.1")
    assert (project.root / "src/greet.o").is_file()  # precondition: the build left products
    assert list((project.root / "tests").rglob("*.bin"))
    tolerated, rc3, log3 = _third(prompt)
    assert tolerated == {C_BROKEN}
    assert rc3 == 0, log3

    _write(project, "src/local.c", "int\tlocal(void);\n\nint\tlocal(void)\n{\n\treturn (1);\n}\n")
    prompt = _prompt(project, tmp_path, "task", "1.1")
    assert (project.root / "src/local.o").is_file()  # the Makefile did compile it
    assert THIRD.search(prompt) is None, prompt
    assert "src/local.c: differs from the last commit, or git hides it" in prompt
