"""Partial checks with a real `make check` (tiered suite).

run_check.sh --subset runs the tests of a task and keeps the rest of the check whole; its
green is its own record. Two shapes of `test` target: one pytest run, and the two passes
of fly-in (the timing tests alone, in serial).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest
from conftest import TOOLKIT, Project, write_control
from i0_projects import install_project

pytestmark = pytest.mark.e2e

FULL_RECORD = "harness-check.ok"
FULL_LOG = "harness-check.log"
PARTIAL = "harness-check-partial.log"
REUSED = "reused the green record"
OWN = "tests/acceptance/test_1.1.1.py"
UNIT = "tests/unit/test_user.py"
FAR = "tests/acceptance/test_1.2.1.py"
TIMING = "tests/acceptance/test_1.3.1.py"
PASS = "def test_ac1() -> None:\n    assert True\n"
FAIL = "def test_ac1() -> None:\n    assert 1 == 2\n"

# An empty TEST_FILES, passed on; empty means everything.
ONE_PASS = "TEST_FILES ?=\ntest:\n\t@$(PYTEST) $(TEST_FILES)\n"
# fly-in's `test`: a pass in parallel without the timing tests, then these in serial. Each
# pass is skipped when the list has nothing for it (with no arguments pytest runs it all).
TWO_PASSES = f"""TEST_FILES ?=
TIMING_TESTS := {TIMING}
PARALLEL := $(filter-out $(TIMING_TESTS),$(TEST_FILES))
SERIAL := $(if $(TEST_FILES),$(filter $(TIMING_TESTS),$(TEST_FILES)),$(TIMING_TESTS))
RUN_PARALLEL := $(if $(TEST_FILES),$(PARALLEL),all)
test:
\t@status=0; \\
\tif [ -n "$(RUN_PARALLEL)" ]; then \\
\t  $(PYTEST) -p no:randomly $(addprefix --ignore=,$(TIMING_TESTS)) $(PARALLEL); rc=$$?; \\
\t  [ $$rc -eq 0 ] || [ $$rc -eq 5 ] || status=$$rc; \\
\tfi; \\
\tif [ -n "$(SERIAL)" ]; then $(PYTEST) $(SERIAL) || status=$$?; fi; \\
\texit $$status
"""


@pytest.fixture(autouse=True)
def no_outer_pytest_options(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)


@dataclass
class Tiered:
    project: Project
    log: Path

    def check(
        self, *args: str, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        self.log.unlink(missing_ok=True)
        return self.project.run("run_check.sh", None, "--record", *args, env=env)

    def subset(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self.check("--subset", "1.1.1", *args)

    def ran(self) -> list[str]:
        """The steps of the last check: the files pytest ran, `lint` and `cov=…`."""
        return sorted(self.log.read_text().split()) if self.log.exists() else []

    def has(self, name: str) -> bool:
        return (self.project.root / ".git" / name).is_file()


def _feature_list(project: Project) -> None:
    def task(tid: str, status: str) -> dict[str, object]:
        sid = f"{tid}.1"
        test = f"tests/acceptance/test_{sid}.py::test_ac1"
        sub = {
            "id": sid, "title": "x", "status": status, "depends": [], "spec": "",
            "files": ["src/pkg/domain/user.py"],
            "acceptance": [{"id": "AC1", "criterion": "works", "test": test}],
        }  # fmt: skip
        return {"id": tid, "title": "x", "phase": "01", "status": status, "subtasks": [sub]}

    tasks = [task("1.1", "in_progress"), task("1.2", "done"), task("1.3", "done")]
    phase = {"id": "01", "title": "x", "status": "in_progress", "tasks": ["1.1", "1.2", "1.3"]}
    project.write("feature_list.json", json.dumps({"phases": [phase], "features": tasks}))


def _tiered(project: Project, tmp_path: Path, test_target: str) -> Tiered:
    """A project on the harness's own `make check`; check.sh is not the point here, so a
    stand-in harness/ carries the real scripts and a green one."""
    lib = tmp_path / "lib"
    lib.mkdir()
    for entry in (TOOLKIT / "lib").iterdir():
        if entry.name != "__pycache__":
            (lib / entry.name).symlink_to(entry)
    for name, text in (
        ("check.sh", "#!/bin/sh\necho invariants-marker\n"),
        ("run_check.sh", (TOOLKIT / "lib/run_check.sh").read_text()),
        ("review_with_codex.sh", (TOOLKIT / "lib/review_with_codex.sh").read_text()),
    ):
        (lib / name).unlink()
        (lib / name).write_text(text)
        (lib / name).chmod(0o755)
    (project.root / "harness").unlink()
    (project.root / "harness").symlink_to(lib)
    log = tmp_path / "ran.txt"
    project.write(
        "conftest.py",
        "import os\n\n\ndef pytest_collection_finish(session):\n"
        "    files = {item.location[0] for item in session.items}\n"
        f"    with open({str(log)!r}, 'a') as out:\n"
        "        print(*sorted(files), file=out)\n",
    )
    project.write(
        "Makefile",
        f"PYTEST := {sys.executable} -m pytest -q -p no:cacheprovider --import-mode=importlib\n"
        f"verify: lint test\nlint:\n\t@echo lint cov=$$HARNESS_NO_COV_THRESHOLD >> {log}\n"
        f"{test_target}env-check:\n\t@true\ninclude harness/harness.mk\n",
    )
    project.write("pyproject.toml", "[project]\nname = 'x'\n")
    project.write(".gitignore", "harness\n.claude/\n__pycache__/\n")
    for rel in (OWN, FAR, TIMING, "tests/unit/test_other.py"):
        project.write(rel, PASS)
    _feature_list(project)
    project.commit_all("base")
    for sid in ("1.2.1", "1.3.1"):  # their close commits: they touched no test
        close = ["git", "commit", "-q", "--allow-empty", "-m", f"feat: x [{sid}]"]
        subprocess.run(close, cwd=project.root, check=True)
    project.write(UNIT, PASS)  # the implementer's, not committed yet
    write_control(project.root)
    return Tiered(project, log)


@pytest.fixture
def tiered(project: Project, tmp_path: Path) -> Tiered:
    return _tiered(project, tmp_path, ONE_PASS)


ALL = sorted([OWN, FAR, TIMING, UNIT, "tests/unit/test_other.py"])


def _text(res: subprocess.CompletedProcess[str]) -> str:
    return res.stdout + res.stderr


# ── what runs ────────────────────────────────────────────────────────────────


def test_a_partial_check_runs_the_tests_of_the_task_and_the_rest_whole(tiered: Tiered) -> None:
    res = tiered.subset()
    assert res.returncode == 0, _text(res)
    assert tiered.ran() == sorted(["cov=1", "lint", OWN, UNIT])
    assert "invariants-marker" in res.stdout
    assert "PARTIAL CHECK of 1.1.1" in res.stdout
    assert f"  - {UNIT}" in res.stdout


def test_a_full_check_keeps_every_test_and_the_threshold(tiered: Tiered) -> None:
    res = tiered.check()
    assert res.returncode == 0, _text(res)
    assert tiered.ran() == sorted(["cov=", "lint", *ALL])


def test_the_log_of_the_gate_says_it_is_partial(tiered: Tiered, tmp_path: Path) -> None:
    tiered.subset("--log", str(tmp_path / "gate.log"))
    text = (tmp_path / "gate.log").read_text()
    assert "PARTIAL CHECK of 1.1.1" in text and f"  - {OWN}" in text
    assert "passed" in text


def test_a_red_test_of_another_zone_shows_only_in_the_full_check(tiered: Tiered) -> None:
    """The accepted cost: a regression appears at task-close."""
    tiered.project.write(FAR, FAIL)
    tiered.project.commit_all("feat: breaks another zone")
    assert tiered.subset().returncode == 0
    assert tiered.check().returncode != 0


def test_a_red_test_of_the_task_is_red(tiered: Tiered) -> None:
    tiered.project.write(OWN, FAIL)
    assert tiered.subset().returncode != 0


def test_two_passes_take_the_list_too(project: Project, tmp_path: Path) -> None:
    tiered = _tiered(project, tmp_path, TWO_PASSES)
    assert tiered.check().returncode == 0
    assert tiered.ran() == sorted(["cov=", "lint", *ALL])  # the timing test only once
    assert tiered.subset().returncode == 0
    assert tiered.ran() == sorted(["cov=1", "lint", OWN, UNIT])
    assert tiered.check("--subset", "1.3.1").returncode == 0  # its own test is a timing one
    assert tiered.ran() == sorted(["cov=1", "lint", TIMING, UNIT])


# ── its green is another record ──────────────────────────────────────────────


def test_a_partial_green_is_never_the_full_one(tiered: Tiered) -> None:
    assert tiered.subset().returncode == 0
    assert tiered.has(PARTIAL)
    assert not tiered.has(FULL_RECORD) and not tiered.has(FULL_LOG)
    res = tiered.check("--reuse")  # what task-close, phase-close and the PR ask
    assert REUSED not in _text(res)
    assert set(ALL) <= set(tiered.ran())
    assert tiered.has(FULL_RECORD)


def test_the_pr_barrier_runs_the_full_suite_after_a_partial_green(tiered: Tiered) -> None:
    root = tiered.project.root
    subprocess.run(["git", "switch", "-qc", "feat/1.1-x"], cwd=root, check=True)
    tiered.project.commit_all("feat: user [1.1.1]")
    assert tiered.subset().returncode == 0
    tiered.log.unlink()
    res = tiered.project.run("review_with_codex.sh", None, "pr", "1.1")
    assert set(ALL) <= set(tiered.ran()), _text(res)


def test_the_same_partial_check_is_reused(tiered: Tiered) -> None:
    tiered.subset()
    res = tiered.subset("--reuse")
    assert res.returncode == 0 and tiered.ran() == []
    assert REUSED in res.stdout and "this partial check" in res.stdout
    assert "PARTIAL CHECK of 1.1.1" in res.stdout
    tiered.check("--subset", "1.2.1", "--reuse")  # another list
    assert FAR in tiered.ran()
    tiered.project.write(UNIT, PASS + "# changed\n")
    tiered.subset("--reuse")
    assert UNIT in tiered.ran()


def test_a_partial_check_takes_a_full_green(tiered: Tiered) -> None:
    tiered.check()
    res = tiered.subset("--reuse")
    assert res.returncode == 0 and tiered.ran() == []
    assert REUSED in res.stdout
    assert tiered.has(FULL_RECORD)


def test_a_partial_green_leaves_the_full_record_alone(tiered: Tiered) -> None:
    tiered.check()
    tiered.subset()
    assert tiered.has(FULL_RECORD) and tiered.has(FULL_LOG) and tiered.has(PARTIAL)


@pytest.mark.parametrize("how", ["partial", "full", "direct"])
def test_a_red_run_drops_every_record(tiered: Tiered, tmp_path: Path, how: str) -> None:
    flag = tmp_path / "red"
    tiered.project.write(
        OWN, f"import os\n\n\ndef test_ac1():\n    assert not os.path.exists({str(flag)!r})\n"
    )
    assert tiered.check().returncode == 0
    assert tiered.subset().returncode == 0
    flag.touch()  # outside the tree: the same state, now red
    if how == "direct":
        res = subprocess.run(
            ["make", "check"], cwd=tiered.project.root, capture_output=True, text=True, check=False
        )
    else:
        res = tiered.subset() if how == "partial" else tiered.check()
    assert res.returncode != 0
    assert not any(tiered.has(name) for name in (FULL_RECORD, FULL_LOG, PARTIAL))


def test_a_doubt_runs_and_records_the_full_check(tiered: Tiered) -> None:
    tiered.project.write("tests/conftest.py", "# new\n")
    res = tiered.subset()
    assert res.returncode == 0, _text(res)
    assert tiered.ran() == sorted(["cov=", "lint", *ALL])
    assert "full suite, not only the tests of 1.1.1: tests/conftest.py" in res.stdout
    assert "PARTIAL CHECK" not in res.stdout
    assert tiered.has(FULL_RECORD) and not tiered.has(PARTIAL)


@pytest.mark.parametrize("also", ["", "pyproject.toml"])
def test_a_file_git_ignores_reuses_no_green(tiered: Tiered, also: str) -> None:
    """The records do not describe an ignored file: a green from before it says nothing."""
    tiered.project.write(".gitignore", "harness\n.claude/\n__pycache__/\n*.json\n")
    if also:
        tiered.project.write(also, "[project]\nname = 'y'\n")
    tiered.check()
    tiered.project.write("tests/fixtures/accounts.json", "{}\n")
    res = tiered.subset("--reuse")
    assert tiered.ran() == sorted(["cov=", "lint", *ALL]), _text(res)


def test_a_counterfactual_partial_check_records_nothing(tiered: Tiered) -> None:
    res = tiered.subset("--assume", "task:1.1")
    assert res.returncode == 0, _text(res)
    assert tiered.ran() == sorted(["cov=1", "lint", OWN, UNIT])
    assert not tiered.has(FULL_RECORD) and not tiered.has(PARTIAL)


def test_a_startup_hook_runs_everything(tiered: Tiered) -> None:
    tiered.project.write("src/sitecustomize.py", "")
    res = tiered.subset()
    assert set(ALL) <= set(tiered.ran()), _text(res)


# ── the oracles out of the list are not missing evidence ─────────────────────


def test_only_the_selected_oracles_need_evidence(tiered: Tiered) -> None:
    project = tiered.project
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project.root)}
    for sid in ("1.1.1", "1.2.1"):
        rel = f"tests/acceptance/test_{sid}.py"
        digest = subprocess.run(
            ["sha256sum", rel], cwd=project.root, text=True, capture_output=True, check=True
        ).stdout
        project.write(f"progress/acceptance_{sid}.sha256", digest)
    for args in (["baseline-create", "--from", "HEAD"], ["baseline-seal"]):
        subprocess.run(
            ["python3", str(TOOLKIT / "lib/_oracle.py"), *args],
            cwd=project.root, env=env, check=True, capture_output=True,
        )  # fmt: skip
    project.commit_all("chore: baseline")
    res = tiered.subset()
    assert "not executed by the normal check" not in _text(res), _text(res)
    assert tiered.has(PARTIAL)
    project.write(OWN, "import pytest\n\npytestmark = pytest.mark.skip\n\n\n" + PASS)
    res = tiered.subset()
    assert f"oracle {OWN}: not executed" in _text(res)  # a selected one still does


# ── the re-gate's third run ──────────────────────────────────────────────────


def _tolerating(tiered: Tiered, tmp_path: Path, files: str, *task: str) -> tuple[int, str]:
    """run_check_tolerating as the gate script defines it, on its own."""
    source = (TOOLKIT / "lib/review_with_codex.sh").read_text()
    start = source.index("read_tests_var() {")
    body = source[start : source.index("\nnew_log() {")]
    log = tmp_path / "third.log"
    script = (
        f'set -uo pipefail\nHARNESS_DIR="{tiered.project.root}/harness"\n'
        f'. "$HARNESS_DIR/_clean_env.sh"\n{body}\nrun_check_tolerating "$@"\n'
    )
    tiered.log.unlink(missing_ok=True)
    res = subprocess.run(
        ["bash", "-c", script, "t", str(log), "task:1.1", files, *task],
        cwd=tiered.project.root, text=True, capture_output=True, check=False,
        env={**os.environ, "TEST_FILES": FAR},
    )  # fmt: skip
    return res.returncode, log.read_text() if log.exists() else _text(res)


def test_the_third_run_leaves_t_out_of_the_list(tiered: Tiered, tmp_path: Path) -> None:
    tiered.project.write(OWN, FAIL)  # red by design
    tiered.project.commit_all("chore: oracle")
    tiered.project.write(UNIT, PASS + "# changed\n")
    rc, log = _tolerating(tiered, tmp_path, OWN, "1.1.1")
    assert rc == 0, log
    assert tiered.ran() == sorted(["cov=1", "lint", UNIT])
    assert "PARTIAL CHECK of 1.1.1" in log
    rc, log = _tolerating(tiered, tmp_path, OWN)  # as every gate calls it today
    assert rc == 0, log
    assert tiered.ran() == sorted(["cov=1", "lint", *(set(ALL) - {OWN})])
    assert "PARTIAL CHECK" not in log


def test_the_third_run_with_nothing_else_to_run_runs_the_rest(
    tiered: Tiered, tmp_path: Path
) -> None:
    tiered.project.write(OWN, FAIL)
    rc, log = _tolerating(tiered, tmp_path, f"{OWN}\n{UNIT}", "1.1.1")
    assert rc == 0, log
    assert tiered.ran() == sorted(["cov=1", "lint", *(set(ALL) - {OWN, UNIT})])


# ── the steps of a subtask ───────────────────────────────────────────────────

# The implementer's hook, the gates in manual mode: what each one asks of the check.
SUBTASK_STEPS = ("stop", "plan", "code")


def _stop_command() -> str:
    for line in (TOOLKIT / "agents/implementer.md").read_text().splitlines():
        if line.strip().startswith("command: '"):
            return line.strip()[len("command: '") : -1].replace("''", "'")
    raise AssertionError("no Stop hook command")


def _step(tiered: Tiered, step: str) -> subprocess.CompletedProcess[str]:
    tiered.log.unlink(missing_ok=True)
    if step != "stop":
        return tiered.project.run("review_with_codex.sh", None, step, "1.1.1")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HARNESS_")}
    return subprocess.run(
        ["sh", "-c", _stop_command()], input='{"stop_hook_active": false}', text=True,
        cwd=tiered.project.root, env={**env, "CLAUDE_PROJECT_DIR": str(tiered.project.root)},
        capture_output=True, check=False,
    )  # fmt: skip


@pytest.mark.parametrize("step", SUBTASK_STEPS)
def test_a_step_of_a_subtask_runs_the_tests_of_its_task(tiered: Tiered, step: str) -> None:
    res = _step(tiered, step)
    assert res.returncode == 0, _text(res)
    assert tiered.ran() == sorted(["cov=1", "lint", OWN, UNIT])
    assert tiered.has(PARTIAL) and not tiered.has(FULL_RECORD)


@pytest.mark.parametrize("step", SUBTASK_STEPS)
def test_without_the_declaration_a_step_runs_everything(
    project: Project, tmp_path: Path, step: str
) -> None:
    tiered = _tiered(project, tmp_path, "test:\n\t@$(PYTEST)\n")
    res = _step(tiered, step)
    assert res.returncode == 0, _text(res)
    assert tiered.ran() == sorted(["cov=", "lint", *ALL])
    assert tiered.has(FULL_RECORD) and not tiered.has(PARTIAL)
    for word in ("PARTIAL CHECK", "TEST_FILES", "full suite"):
        assert word not in _text(res)


def test_the_code_gate_takes_the_partial_check_of_the_stop(tiered: Tiered) -> None:
    assert _step(tiered, "stop").returncode == 0
    res = _step(tiered, "code")
    assert res.returncode == 0 and tiered.ran() == [], _text(res)
    assert REUSED in res.stdout


def test_the_prompt_says_what_a_partial_check_is(tiered: Tiered) -> None:
    partial = _step(tiered, "code").stdout
    assert "PARTIAL CHECK" in partial and "task-close" in partial
    tiered.project.write("tests/conftest.py", "# a doubt: everything runs\n")
    assert "PARTIAL CHECK" not in _step(tiered, "plan").stdout


# ── the tests that `make test` leaves out: only the task-close runs them ─────

E2E = "tests/e2e/test_flow.py"
INTEGRATION = "tests/integration/test_db.py"
MARK = "import pytest\n\npytestmark = pytest.mark.{0}\n\n\n"
# `make test` deselects them; each marker has its own target, green when it has no test.
SELECTED = (
    "TEST_FILES :=\nTEST_SELECT := not integration and not e2e\n"
    'test:\n\t@$(PYTEST) -m "$(TEST_SELECT)" $(TEST_FILES)\n'
    + "".join(
        f"test-{marker}:\n\t@$(PYTEST) -m {marker} || [ $$? -eq 5 ]\n"
        for marker in ("integration", "e2e")
    )
)


@pytest.fixture
def marked(project: Project, tmp_path: Path) -> Tiered:
    tiered = _tiered(project, tmp_path, SELECTED)
    project.write(E2E, MARK.format("e2e") + PASS)
    project.write(INTEGRATION, MARK.format("integration") + PASS)
    project.commit_all("chore: marked tests")
    return tiered


def _left_out(tiered: Tiered, tmp_path: Path, env: dict[str, str] | None = None) -> tuple[int, str]:
    log = tmp_path / "close.log"
    log.write_text("the check\n")
    tiered.log.unlink(missing_ok=True)
    args = ("--decision", "--left-out", "--log", str(log))
    res = tiered.project.run("run_check.sh", None, *args, env=env)
    assert log.read_text().startswith("the check\n")  # it goes after the check's own
    return res.returncode, log.read_text() + _text(res)


def test_the_left_out_tests_run_after_the_check(marked: Tiered, tmp_path: Path) -> None:
    assert marked.check().returncode == 0
    assert marked.ran() == sorted(["cov=", "lint", *ALL])
    rc, out = _left_out(marked, tmp_path)
    assert rc == 0, out
    assert marked.ran() == [E2E, INTEGRATION]
    assert "LEFT-OUT TESTS" in out
    assert marked.has(FULL_RECORD)


def test_every_red_left_out_test_is_seen_in_one_run(marked: Tiered, tmp_path: Path) -> None:
    for rel, marker in ((E2E, "e2e"), (INTEGRATION, "integration")):
        marked.project.write(rel, MARK.format(marker) + FAIL)
    rc, out = _left_out(marked, tmp_path)
    assert rc != 0
    assert f"FAILED {E2E}" in out and f"FAILED {INTEGRATION}" in out


def test_two_targets_on_one_recipe_both_run(marked: Tiered, tmp_path: Path) -> None:
    """Make builds a shared prerequisite once: with both in one command, only the first runs."""
    makefile = marked.project.root / "Makefile"
    text = makefile.read_text()
    start = text.index("test-integration:")
    end = text.index("env-check:")
    shared = (
        "test-integration: WHAT := integration\ntest-e2e: WHAT := e2e\n"
        "test-integration test-e2e: marked\nmarked:\n\t@$(PYTEST) -m $(WHAT)\n"
    )
    makefile.write_text(text[:start] + shared + text[end:])
    rc, out = _left_out(marked, tmp_path)
    assert rc == 0, out
    assert marked.ran() == [E2E, INTEGRATION]


def test_no_left_out_test_is_green(tiered: Tiered, tmp_path: Path) -> None:
    tiered.project.write(
        "Makefile",
        (tiered.project.root / "Makefile").read_text().replace(ONE_PASS, SELECTED),
    )
    rc, out = _left_out(tiered, tmp_path)
    assert rc == 0, out
    assert tiered.ran() == []


def test_a_project_that_runs_everything_adds_nothing(tiered: Tiered, tmp_path: Path) -> None:
    tiered.project.write(E2E, MARK.format("e2e") + FAIL)
    rc, out = _left_out(tiered, tmp_path, {"TEST_SELECT": "not e2e"})
    assert (rc, out) == (0, "the check\n")
    assert tiered.ran() == []


def test_a_missing_target_is_red_and_says_so(marked: Tiered, tmp_path: Path) -> None:
    makefile = marked.project.root / "Makefile"
    makefile.write_text(makefile.read_text().replace("test-e2e:", "other:"))
    rc, out = _left_out(marked, tmp_path)
    assert rc != 0 and "test-e2e" in out
    assert marked.ran() == []


def test_the_left_out_tests_wait_for_the_check_lock(marked: Tiered, tmp_path: Path) -> None:
    lock = marked.project.root / ".git/harness-check.lock"
    holder = subprocess.Popen(["flock", str(lock), "sh", "-c", "echo held; sleep 30"],
                              stdout=subprocess.PIPE, text=True)  # fmt: skip
    try:
        assert holder.stdout is not None and holder.stdout.readline() == "held\n"
        rc, out = _left_out(marked, tmp_path, {"HARNESS_CHECK_LOCK_TIMEOUT": "1"})
    finally:
        holder.terminate()
        holder.wait()
    assert rc != 0 and "timed out" in out
    assert marked.ran() == []


def test_the_log_says_why_a_left_out_test_was_skipped(marked: Tiered, tmp_path: Path) -> None:
    """A skip is not red (it may be of another platform), and may hide a service that is not
    there: the reviewer has to see its reason, and refuse then."""
    skip = "def test_ac1() -> None:\n    pytest.skip('no database here')\n"
    marked.project.write(INTEGRATION, MARK.format("integration") + skip)
    rc, out = _left_out(marked, tmp_path)
    assert rc == 0 and "SKIPPED [1]" in out and "no database here" in out
    marked.project.write(E2E, MARK.format("e2e") + FAIL)
    _, out = _left_out(marked, tmp_path)
    assert "SKIPPED [1]" in out and "no database here" in out
    assert f"FAILED {E2E}" in out


def test_a_left_out_test_may_run_the_check_itself(marked: Tiered, tmp_path: Path) -> None:
    """As a test of the check: the lock is held, so a `make check` inside does not wait for it."""
    held = "def test_ac1() -> None:\n    assert os.environ['HARNESS_CHECK_LOCK_HELD'] == '1'\n"
    marked.project.write(E2E, "import os\n\n" + MARK.format("e2e") + held)
    rc, out = _left_out(marked, tmp_path)
    assert rc == 0, out


def test_the_steps_of_a_subtask_never_run_them(marked: Tiered) -> None:
    for step in SUBTASK_STEPS:
        res = _step(marked, step)
        assert not {E2E, INTEGRATION} & set(marked.ran()), step
        assert "LEFT-OUT TESTS" not in _text(res)


# ── a real installed project ─────────────────────────────────────────────────


def test_an_installed_project_with_the_template_target(tmp_path: Path) -> None:
    """templates/Makefile on the real toolchain: the coverage threshold is off in the
    partial check and on in the full one."""
    project = install_project(tmp_path, "python")
    pyproject = project.root / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace("fail_under = 0", "fail_under = 80"))
    (project.root / "src/demo/greet.py").write_text(
        'def greet(name: str) -> str:\n    return f"hello {name}"\n'
    )
    project.run("git", "add", "-A")
    project.run("git", "commit", "-qm", "chore: tiered suite")
    res = project.run("python3", "harness/_test_select.py", "active")
    assert res.returncode == 0, _text(res)
    unit = project.root / "tests/unit/test_greet.py"
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text('def test_one() -> None:\n    """One."""\n    assert True\n')
    rel = "TEST_FILES=tests/unit/test_greet.py"
    full = project.run("make", "test", rel)
    assert full.returncode != 0 and "fail-under=80" in _text(full), _text(full)
    partial = project.run("env", "HARNESS_NO_COV_THRESHOLD=1", "make", "test", rel)
    assert partial.returncode == 0, _text(partial)
