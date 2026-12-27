"""Tiered suite, delivery 1: which tests a subtask step runs (lib/_test_select.py), and
the partial green record that never stands for the full one.

Off by default: only a project whose Makefile declares an empty TEST_FILES has it. The
selection is the tests that the acceptance criteria of the whole task name, plus the ones
its closed subtasks and the current diff touch. Any doubt means the full suite.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import _green_seal
import pytest
from conftest import TOOLKIT, Plan, Project, bash_payload, write_payload

BLOCKED = 2
FULL, OFF = 3, 4
PARTIAL = "harness-check-partial.log"
TIERED = "TEST_FILES ?=\nverify: test\ntest:\n\tpytest $(TEST_FILES)\n"
TEST = "def test_ac1_works() -> None:\n    pass\n"


def _oracle(sid: str) -> str:
    return f"tests/acceptance/test_{sid}.py"


def _git(root: Path, *args: str) -> None:
    ident = ("-c", "user.name=t", "-c", "user.email=t@t")
    subprocess.run(["git", *ident, *args], cwd=root, check=True, capture_output=True, text=True)


def _put(plan: Plan, rel: str, text: str = TEST) -> None:
    path = plan.root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _commit(plan: Plan, message: str) -> None:
    _git(plan.root, "add", "-A")
    _git(plan.root, "commit", "-q", "--allow-empty", "-m", message)


@pytest.fixture
def tiered(plan: Plan) -> Plan:
    """Task 1.1: 1.1.1 done (its close touched a unit test), 1.1.2 in progress, 1.1.3
    pending; task 1.2 has its own tests. Everything is committed."""
    plan.phase("01", "1.1", "1.2")
    plan.sub("1.1.1", "done").sub("1.1.2", "in_progress", "1.1.1").sub("1.1.3")
    plan.sub("1.2.1", "done").sync()
    _put(plan, "Makefile", TIERED)
    _put(plan, "pyproject.toml", "[project]\nname = 'x'\n")
    _put(plan, "tests/unit/test_far.py")
    _put(plan, _oracle("1.2.1"))
    _git(plan.root, "init", "-q")
    _commit(plan, "feat: other zone [1.2.1]")
    _put(plan, _oracle("1.1.1"))
    _put(plan, "tests/unit/test_m111.py")
    _commit(plan, "feat: first [1.1.1]")
    return plan


BASE = [_oracle("1.1.1"), "tests/unit/test_m111.py"]


def _select(
    plan: Plan, target: str = "1.1.2", *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["python3", str(TOOLKIT / "lib" / "_test_select.py"), "select", target, *args],
        cwd=plan.root,
        env={**os.environ, **(env or {})},
        text=True,
        capture_output=True,
        check=False,
    )


def _files(plan: Plan, target: str = "1.1.2", *args: str) -> list[str]:
    res = _select(plan, target, *args)
    assert res.returncode == 0, res.stdout + res.stderr
    return res.stdout.splitlines()


def _full(plan: Plan, target: str = "1.1.2", *args: str) -> str:
    res = _select(plan, target, *args)
    assert res.returncode == FULL, res.stdout + res.stderr
    return res.stdout


def _fresh(plan: Plan) -> str:
    """The full suite, and no saved green stands for it."""
    res = _select(plan, "1.1.2")
    assert res.returncode == 5, res.stdout + res.stderr
    return res.stdout


# ── what is selected ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("target", ["1.1", "1.1.1", "1.1.2", "1.1.3"])
def test_a_subtask_runs_the_tests_of_its_whole_task(tiered: Plan, target: str) -> None:
    assert _files(tiered, target) == BASE


def test_the_oracle_of_the_subtask_in_progress_is_in(tiered: Plan) -> None:
    _put(tiered, _oracle("1.1.2"))
    assert _files(tiered) == sorted([*BASE, _oracle("1.1.2")])


def test_touched_tests_of_any_zone_are_in(tiered: Plan) -> None:
    _put(tiered, "tests/unit/test_far.py", TEST + "# changed\n")
    _put(tiered, "tests/unit/deep/test_new.py")
    _put(tiered, "tests/unit/test_staged.py")
    _git(tiered.root, "add", "tests/unit/test_staged.py")
    added = ["tests/unit/deep/test_new.py", "tests/unit/test_far.py", "tests/unit/test_staged.py"]
    assert _files(tiered) == sorted([*BASE, *added])


@pytest.mark.parametrize("renamed", [False, True])
def test_a_closed_test_a_later_commit_removed_runs_everything(tiered: Plan, renamed: bool) -> None:
    old = tiered.root / "tests/unit/test_m111.py"
    if renamed:
        old.rename(old.with_name("test_new.py"))
    else:
        old.unlink()
    _commit(tiered, "tidy")
    assert "tests/unit/test_m111.py" in _full(tiered)


def test_a_criterion_may_name_a_test_out_of_acceptance(tiered: Plan) -> None:
    spec = tiered.root / "docs/plan/phase-01-p01/1.1.3-s.md"
    spec.write_text(spec.read_text().replace(_oracle("1.1.3"), "tests/unit/test_far.py"))
    assert tiered.run_py("sync_plan.py").returncode == 0
    assert _files(tiered) == sorted([*BASE, "tests/unit/test_far.py"])


@pytest.mark.parametrize(
    "rel",
    ["src/app/m112.py", "docs/reference/x.md", "progress/impl_1.1.2.md", "README.md",
     "changelog.d/1.1.md"],
)  # fmt: skip
def test_code_and_notes_keep_the_selection(tiered: Plan, rel: str) -> None:
    _put(tiered, rel, "x = 1\n")
    assert _files(tiered) == BASE


def _declare(plan: Plan, rel: str) -> None:
    spec = plan.root / "docs/plan/phase-01-p01/1.1.2-s.md"
    spec.write_text(spec.read_text().replace("src/app/m112.py", rel))
    assert plan.run_py("sync_plan.py").returncode == 0


def test_a_declared_file_out_of_src_keeps_the_selection(tiered: Plan) -> None:
    _put(tiered, "main.py", "x = 1\n")
    assert "main.py" in _full(tiered)
    _declare(tiered, "main.py")
    assert _files(tiered) == BASE


def test_the_source_dirs_of_the_project_count(tiered: Plan) -> None:
    tiered.config('[scope]\nsrc_dirs = ["app"]\n')
    _commit(tiered, "config")
    _put(tiered, "app/m.py", "x = 1\n")
    assert _files(tiered) == BASE
    _put(tiered, "src/app/other.py", "x = 1\n")
    assert "src/app/other.py" in _full(tiered)


# ── any doubt: the full suite ────────────────────────────────────────────────


@pytest.mark.parametrize(
    "rel",
    ["pyproject.toml", "uv.lock", "Makefile", "GNUmakefile", "tools/x.mk", "setup.cfg", "tox.ini",
     "pytest.ini", ".python-version", "harness.toml", "conftest.py", "src/app/conftest.py",
     "tests/conftest.py", "tests/unit/conftest.py", "tests/support/helper.py",
     "tests/support/test_like.py", "tests/fixtures/a.json", "tests/fixtures/test_data.py",
     "tests/unit/__init__.py", "tests/unit/data.txt", "maps/easy.txt", "tests/unit/test_a b.py"],
)  # fmt: skip
def test_a_change_that_can_reach_any_test_runs_everything(tiered: Plan, rel: str) -> None:
    text = TIERED + "# changed\n" if rel in ("Makefile", "GNUmakefile") else "# changed\n"
    _put(tiered, rel, text)
    assert rel.split("/")[-1] in _full(tiered)


def test_a_declared_configuration_file_still_runs_everything(tiered: Plan) -> None:
    _declare(tiered, "pyproject.toml")
    _put(tiered, "pyproject.toml", "# changed\n")
    assert "pyproject.toml" in _full(tiered)


@pytest.mark.parametrize("staged", [True, False])
def test_a_deleted_test_runs_everything(tiered: Plan, staged: bool) -> None:
    (tiered.root / "tests/unit/test_far.py").unlink()
    if staged:
        _git(tiered.root, "add", "-A")
    assert "test_far.py" in _full(tiered)


def test_a_renamed_test_runs_everything(tiered: Plan) -> None:
    _git(tiered.root, "mv", "tests/unit/test_far.py", "tests/unit/test_near.py")
    assert "test_far.py" in _full(tiered)


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_hidden_index_flags_run_everything(tiered: Plan, flag: str) -> None:
    _git(tiered.root, "update-index", flag, "pyproject.toml")
    _full(tiered)


def test_a_missing_test_of_a_done_subtask_runs_everything(tiered: Plan) -> None:
    (tiered.root / _oracle("1.1.1")).unlink()
    _commit(tiered, "lost")
    assert _oracle("1.1.1") in _full(tiered)


def test_a_missing_sealed_oracle_runs_everything(tiered: Plan) -> None:
    _put(tiered, "progress/acceptance_1.1.2.sha256", f"{'0' * 64}  {_oracle('1.1.2')}\n")
    assert _oracle("1.1.2") in _full(tiered)


def test_a_done_subtask_without_its_close_commit_runs_everything(tiered: Plan) -> None:
    tiered.sub("1.1.3", "done").sync()
    _put(tiered, _oracle("1.1.3"))
    assert "1.1.3" in _full(tiered)


@pytest.mark.parametrize("test", ["", "by hand", "src/app/x.py::test_a", "tests/../x/test_a.py"])
def test_a_criterion_without_a_usable_test_runs_everything(tiered: Plan, test: str) -> None:
    spec = tiered.root / "docs/plan/phase-01-p01/1.1.3-s.md"
    old = f"{_oracle('1.1.3')}::test_ac1_works"
    spec.write_text(spec.read_text().replace(old, test))
    assert tiered.run_py("sync_plan.py").returncode == 0
    assert "1.1.3" in _full(tiered)


def test_a_subtask_without_criteria_runs_everything(tiered: Plan) -> None:
    spec = tiered.root / "docs/plan/phase-01-p01/1.1.3-s.md"
    spec.write_text(spec.read_text().split("- acceptance:")[0])
    assert tiered.run_py("sync_plan.py").returncode == 0
    assert "1.1.3" in _full(tiered)


def test_a_task_with_no_test_yet_runs_everything(plan: Plan) -> None:
    plan.phase("01", "1.1").sub("1.1.1", "in_progress").sync()
    _put(plan, "Makefile", TIERED)
    _put(plan, "pyproject.toml", "[project]\nname = 'x'\n")
    _git(plan.root, "init", "-q")
    _commit(plan, "base")
    _full(plan, "1.1.1")


def test_a_linked_test_runs_everything(tiered: Plan) -> None:
    (tiered.root / "tests/unit/test_link.py").symlink_to("test_far.py")
    assert "test_link.py" in _full(tiered)


@pytest.mark.parametrize("target", ["ISS-7.1", "ISS-7", "01", "9.9", "9.9.9", "roadmap", "", "-x"])
def test_only_a_task_of_the_plan_has_a_selection(tiered: Plan, target: str) -> None:
    """An issue has no close gate that would run the rest, so its subtasks keep it all."""
    tiered.issue(7).isub("ISS-7.1", "pending").sync()
    _commit(tiered, "issue")
    _full(tiered, target)


def test_outside_git_or_without_a_commit_everything_runs(tiered: Plan) -> None:
    (tiered.root / ".git").rename(tiered.root / "gone")
    _fresh(tiered)
    _git(tiered.root, "init", "-q")
    _full(tiered)


def test_a_c_project_runs_everything(tiered: Plan) -> None:
    _put(tiered, "Makefile", TIERED + "TESTS := tests/acceptance/test_1.1.1.c\n")
    _commit(tiered, "c")
    _full(tiered)


def test_a_project_without_pyproject_runs_everything(tiered: Plan) -> None:
    (tiered.root / "pyproject.toml").unlink()
    _commit(tiered, "no pyproject")
    _full(tiered)


def test_a_makefile_that_drops_the_list_runs_everything(tiered: Plan) -> None:
    only_unit = TIERED.replace("$(TEST_FILES)", "$(filter tests/unit/%,$(TEST_FILES))")
    _put(tiered, "Makefile", only_unit)
    _commit(tiered, "makefile")
    assert _oracle("1.1.1") in _full(tiered)


def test_a_change_outside_a_nested_project_runs_everything(
    tiered: Plan, tmp_path_factory: pytest.TempPathFactory
) -> None:
    repo = tmp_path_factory.mktemp("nested") / "repo"
    inner = repo / "backend"
    repo.mkdir()
    subprocess.run(["cp", "-r", str(tiered.root), str(inner)], check=True)
    subprocess.run(["rm", "-rf", str(inner / ".git")], check=True)
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "feat: first [1.1.1]")
    nested = object.__new__(Plan)
    nested.root = inner
    _put(nested, "tests/unit/test_near.py")
    assert "tests/unit/test_near.py" in _files(nested)
    (repo / "outside.txt").write_text("x\n")
    assert "outside.txt" in _full(nested)


@pytest.mark.parametrize(
    "rel",
    ["tests/conftest.py", "uv.lock", "pytest.ini", ".pytest.ini", "tests/fixtures/a.json",
     "src/app/fixtures/a.json", "tests/support/db.py", "tests/helpers.py"],
)  # fmt: skip
def test_a_configuration_file_git_ignores_runs_everything(tiered: Plan, rel: str) -> None:
    exclude = tiered.root / ".git/info/exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_text(f"/{rel}\n")
    _put(tiered, rel, "# hidden\n")
    assert rel in _fresh(tiered)


def test_ignored_files_no_test_reads_keep_the_selection(tiered: Plan) -> None:
    (tiered.root / ".git/info/exclude").write_text("__pycache__/\n.venv/\n")
    _put(tiered, "tests/fixtures/__pycache__/a.pyc", "")
    _put(tiered, ".venv/lib/pkg/tests/fixtures/a.json", "{}")
    assert _files(tiered) == BASE


@pytest.mark.parametrize("rel", ["fixtures/accounts.json", "src/app/fixtures/a.json"])
def test_a_shared_fixture_runs_everything_even_declared(tiered: Plan, rel: str) -> None:
    _declare(tiered, rel)
    _put(tiered, rel, "{}\n")
    assert rel in _full(tiered)


@pytest.mark.parametrize(
    "recipe",
    [
        "@echo Selected: $(TEST_FILES); pytest $(filter tests/unit/%,$(TEST_FILES))",
        "@echo pytest $(TEST_FILES); pytest tests/unit",
        "pytest tests/unit # $(TEST_FILES)",
        "pytest tests/unit > /dev/null $(TEST_FILES)",
        "pytest --cov $(TEST_FILES)",
        "pytest --own-option $(TEST_FILES)",
        "pytest tests/unit $(addprefix --ignore=,$(TEST_FILES))",
        "pytest tests/unit $(addprefix --ignore ,$(TEST_FILES))",
    ],
)
def test_a_file_named_out_of_the_pytest_command_is_lost(tiered: Plan, recipe: str) -> None:
    _put(tiered, "Makefile", TIERED.replace("pytest $(TEST_FILES)", recipe))
    _commit(tiered, "makefile")
    assert _oracle("1.1.1") in _full(tiered)


# ── the third run leaves the expected-red files out ──────────────────────────


@pytest.mark.parametrize(
    "options", ["-q", "-vv -x", "-n auto", "-n 0 -rA", "--cov=src --no-cov", "-m 'not e2e'"]
)
def test_the_usual_options_before_the_list_keep_the_selection(tiered: Plan, options: str) -> None:
    _put(tiered, "Makefile", TIERED.replace("pytest $", f"uv run pytest {options} $"))
    _commit(tiered, "makefile")
    assert _files(tiered) == BASE


def test_a_makefile_git_ignores_runs_everything(tiered: Plan) -> None:
    _put(tiered, "Makefile", TIERED + "-include local.mk\n")
    _put(tiered, ".gitignore", "local.mk\n")
    _commit(tiered, "makefile")
    assert _files(tiered) == BASE
    _put(tiered, "local.mk", "OPTS := -m fast\n")
    assert "local.mk" in _fresh(tiered)


@pytest.mark.parametrize("rel", ["src/build/own.inc", "own.inc"])
def test_a_changed_included_makefile_runs_everything(tiered: Plan, rel: str) -> None:
    _put(tiered, "Makefile", TIERED + f"include \\\n  {rel}  # ours\n")
    _put(tiered, rel, "A := 1\n")
    _declare(tiered, rel)
    _commit(tiered, "makefile")
    assert _files(tiered) == BASE
    _put(tiered, rel, "A := 2\n")
    assert rel in _full(tiered)


@pytest.mark.parametrize(
    "rel", ["src/app/tests/test_parser.py", "src/app/parser_test.py", "src/app/tests/helpers.py"]
)
@pytest.mark.parametrize("deleted", [False, True])
def test_a_test_out_of_the_test_tree_runs_everything(tiered: Plan, rel: str, deleted: bool) -> None:
    _declare(tiered, rel)
    if deleted:
        _put(tiered, rel)
        _commit(tiered, "parser")
        (tiered.root / rel).unlink()
    else:
        _put(tiered, rel)
    assert rel in _full(tiered)


def test_a_deleted_optional_include_runs_everything(tiered: Plan) -> None:
    _put(tiered, "Makefile", TIERED + "-include src/build/own.inc\n")
    _put(tiered, "src/build/own.inc", "A := 1\n")
    _commit(tiered, "makefile")
    (tiered.root / "src/build/own.inc").unlink()
    assert "src/build/own.inc" in _full(tiered)


@pytest.mark.parametrize("name", ["$(OWN)", "conf/*.mk"])
def test_an_include_that_cannot_be_followed_runs_everything(tiered: Plan, name: str) -> None:
    _put(tiered, "Makefile", TIERED + f"ifdef OWN\ninclude {name}\nendif\n")
    _commit(tiered, "makefile")
    assert "include" in _fresh(tiered)


def test_a_recipe_that_cannot_be_read_runs_everything(tiered: Plan) -> None:
    _put(tiered, "Makefile", TIERED.replace("pytest $", "pytest 'x $"))
    _commit(tiered, "makefile")
    assert "cannot be read" in _full(tiered)


def test_without_takes_files_out(tiered: Plan) -> None:
    """pytest runs a file named on its command line whatever --ignore says."""
    assert _files(tiered, "1.1.2", "--without", _oracle("1.1.1")) == ["tests/unit/test_m111.py"]


def test_another_spelling_of_a_path_is_the_same_file(tiered: Plan) -> None:
    spec = tiered.root / "docs/plan/phase-01-p01/1.1.1-s.md"
    spec.write_text(spec.read_text().replace(_oracle("1.1.1"), "tests/acceptance/./test_1.1.1.py"))
    assert tiered.run_py("sync_plan.py").returncode == 0
    assert _files(tiered) == BASE
    left = _files(tiered, "1.1.2", "--without", "./tests/acceptance//test_1.1.1.py")
    assert left == ["tests/unit/test_m111.py"]


def test_nothing_left_is_the_full_suite_not_an_empty_list(tiered: Plan) -> None:
    _full(tiered, "1.1.2", "--without", ",".join(BASE))


# ── off by default ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "makefile",
    ["verify:\n\t@true\n", "TEST_FILES := tests/unit/test_far.py\n" + TIERED.split("\n", 1)[1],
     "verify: test\ntest:\n\tpytest $(TEST_FILES)\n"],
    ids=["none", "own-default", "never-assigned"],
)  # fmt: skip
def test_a_project_that_does_not_declare_it_is_off(tiered: Plan, makefile: str) -> None:
    _put(tiered, "Makefile", makefile)
    _commit(tiered, "makefile")
    for env in ({}, {"TEST_FILES": "tests/unit/test_far.py"}):
        res = _select(tiered, env=env)
        assert (res.returncode, res.stdout) == (OFF, ""), res.stdout + res.stderr


def test_an_include_nobody_can_follow_does_not_turn_it_on(tiered: Plan) -> None:
    """Off is the full check, with the greens it may reuse today."""
    rest = TIERED.split("\n", 1)[1]
    _put(tiered, "Makefile", f"-include $(wildcard config/*.mk)\n{rest}")
    _commit(tiered, "makefile")
    res = _select(tiered, "1.1.2")
    assert (res.returncode, res.stdout) == (OFF, "")


def test_a_declaration_for_only_some_goals_runs_everything(tiered: Plan) -> None:
    head, rest = TIERED.split("\n", 1)
    _put(tiered, "Makefile", f"ifeq ($(MAKECMDGOALS),verify)\n{head}\nendif\n{rest}")
    _commit(tiered, "makefile")
    _full(tiered)


def test_the_templates_do_not_declare_it_yet() -> None:
    for template in ("templates", "templates-c"):
        assert "TEST_FILES" not in (TOOLKIT / template / "Makefile").read_text()


def test_an_inherited_value_does_not_turn_a_declared_one_off(tiered: Plan) -> None:
    res = _select(tiered, env={"TEST_FILES": "tests/unit/test_far.py"})
    assert res.stdout.splitlines() == BASE


def test_no_step_asks_for_it_yet() -> None:
    """Delivery 1 is the base: the gates call every check without a task."""
    for path in [*(TOOLKIT / "lib").glob("*.sh"), *(TOOLKIT / "agents").glob("*.md")]:
        for line in path.read_text().splitlines():
            if path.name == "run_check.sh" or line.lstrip().startswith("#"):
                continue
            passed_on = re.sub(r'\$\{([23]):\+--subset "\$\1"\}', "", line)
            assert "--subset" not in passed_on, (path.name, line)
    text = (TOOLKIT / "lib/review_with_codex.sh").read_text()
    for call in ('run_check_reusing "$CHECK_LOG" ;;', 'run_check_recorded "$CHECK_LOG" ;;',
                 'run_check_assuming "$ASSUME_LOG" "$ASSUME"\n', 'run_check_recorded "$log"; then',
                 'run_check_tolerating "$log" "$target" "$files"; rc=$?'):  # fmt: skip
        assert call in text, call


# ── the partial record is another record ─────────────────────────────────────


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    return root


def test_each_record_is_only_what_it_is(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    full, partial = root / ".git/harness-check.log", root / f".git/{PARTIAL}"
    _green_seal.save(root, "fp", "env", b"some", "sel")
    assert partial.is_file() and not full.exists()
    assert _green_seal.load(root, "fp", "env", "sel") is not None
    assert _green_seal.load(root, "fp", "env", "other") is None
    partial.rename(full)
    assert _green_seal.load(root, "fp", "env") is None
    _green_seal.save(root, "fp", "env", b"all")
    assert _green_seal.load(root, "fp", "env") is not None
    full.rename(partial)
    assert _green_seal.load(root, "fp", "env", "sel") is None


def test_a_partial_record_does_not_allow_a_manual_commit(project: Project) -> None:
    fp = project.run("run_check.sh", None, "--validate")
    assert fp.returncode == 0
    digest = subprocess.run(
        ["python3", str(TOOLKIT / "lib/_guard.py"), "fingerprint"],
        cwd=project.root, text=True, capture_output=True, check=True,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project.root)},
    ).stdout.strip()  # fmt: skip
    _green_seal.save(project.root, digest, "env", b"ok", "sel")
    payload = bash_payload("git commit -m x")
    res = project.run("guard_bash.sh", payload, env={"HARNESS_ALLOW_COMMIT": "1"})
    assert "there is no green record" in res.stdout, res.stdout + res.stderr
    assert "no green full check" in project.run("stop_gate.sh", {}).stdout


def test_claude_cannot_write_the_partial_record(project: Project, tmp_path: Path) -> None:
    line = tmp_path / "line"
    _git(project.root, "worktree", "add", "-q", "-b", "line", str(line))
    (line / "harness").symlink_to(TOOLKIT / "lib")
    places = (
        (project, project.root / ".git" / PARTIAL),
        (Project(line), project.root / ".git/worktrees/line" / PARTIAL),
    )
    for where, target in places:
        assert where.run("guard_write.sh", write_payload(target)).returncode == BLOCKED
        for command in (
            f"echo x > {target}",
            f"cp /tmp/x {target}",
            f'echo x > "$(git rev-parse --git-path {PARTIAL})"',
            "python3 harness/_green_seal.py write a b /tmp/log sel",
        ):
            res = where.run("guard_bash.sh", bash_payload(command))
            assert res.returncode == BLOCKED, command


# ── without the declaration the launcher is the one of today ─────────────────


OWN_CHECK = "check:\n\t@echo files=[$(TEST_FILES)] cov=[$$HARNESS_NO_COV_THRESHOLD]\n"


def _launch(
    project: Project, *args: str, env: dict[str, str] | None = None
) -> tuple[int, str, str]:
    res = project.run("run_check.sh", None, *args, env=env)
    return res.returncode, res.stdout, res.stderr


@pytest.mark.parametrize("args", [(), ("--record",), ("--decision", "--record", "--reuse")])
def test_asking_for_a_subset_changes_nothing_when_off(
    project: Project, args: tuple[str, ...]
) -> None:
    project.write("Makefile", OWN_CHECK)
    project.commit_all("makefile")
    record = project.root / ".git/harness-check.ok"
    plain = _launch(project, *args)
    kept = record.read_text() if record.exists() else None
    assert (kept is not None) == ("--record" in args)
    for name in ("harness-check.ok", "harness-check.log"):
        (project.root / ".git" / name).unlink(missing_ok=True)
    asked = _launch(project, *args, "--subset", "1.1.1")
    assert asked == plain
    assert (record.read_text() if record.exists() else None) == kept
    assert not (project.root / ".git" / PARTIAL).exists()


def test_a_variable_of_an_undeclared_project_still_passes(project: Project) -> None:
    project.write("Makefile", OWN_CHECK)
    project.commit_all("makefile")
    _, out, err = _launch(project, env={"TEST_FILES": "mine"})
    assert "files=[mine]" in out
    assert "TEST_FILES is set" not in out + err


def test_an_inherited_list_never_shrinks_a_full_check(project: Project) -> None:
    project.write("Makefile", "TEST_FILES ?=\n" + OWN_CHECK)
    project.commit_all("makefile")
    _, out, err = _launch(project, "--record", env={"TEST_FILES": "tests/unit/test_far.py"})
    assert "files=[]" in out
    assert "TEST_FILES is set" in out + err


@pytest.mark.parametrize("goals", ["check", "verify", "check verify", "test"])
def test_a_conditional_declaration_does_not_let_a_list_in(project: Project, goals: str) -> None:
    conditional = f"ifneq ($(filter {goals},$(MAKECMDGOALS)),)\nTEST_FILES ?=\nendif\n"
    project.write("Makefile", conditional + OWN_CHECK)
    project.commit_all("makefile")
    _, out, err = _launch(project, "--record", env={"TEST_FILES": "tests/unit/test_far.py"})
    assert "files=[]" in out, out + err


@pytest.mark.parametrize(
    "condition",
    ["ifdef HARNESS_RUN_CHECK", "ifeq ($(MAKELEVEL),0)", "ifneq ($(MAKELEVEL),0)",
     "ifdef HARNESS_CHECK_LOCK_HELD", "ifdef ANYTHING_ELSE"],
)  # fmt: skip
@pytest.mark.parametrize("included", ["", "always", "under it"])
def test_a_declaration_only_in_the_real_run_does_not_let_a_list_in(
    project: Project, condition: str, included: str
) -> None:
    declaration = "TEST_FILES ?=\n"
    if included == "under it":
        project.write("own.mk", declaration)
        declaration = "include own.mk\n"
    declaration = f"{condition}\n{declaration}endif\n"
    if included == "always":
        project.write("own.mk", declaration)
        declaration = "include own.mk\n"
    project.write("Makefile", declaration + OWN_CHECK)
    project.commit_all("makefile")
    _, out, err = _launch(project, "--record", env={"TEST_FILES": "tests/unit/test_far.py"})
    assert "files=[]" in out, out + err


@pytest.mark.parametrize(
    "line", ["check: TEST_FILES ?=", "check: export TEST_FILES ?= # ours", "%k: TEST_FILES ?="]
)
def test_a_declaration_of_one_target_does_not_let_a_list_in(project: Project, line: str) -> None:
    project.write("Makefile", f"{line}\n{OWN_CHECK}")
    project.commit_all("makefile")
    _, out, err = _launch(project, "--record", env={"TEST_FILES": "tests/unit/test_far.py"})
    assert "files=[]" in out, out + err


@pytest.mark.parametrize(
    "include", ["$(wildcard config/*.mk)", "config/*.mk", "build\\ rules/tests.mk"]
)
def test_an_include_that_is_no_plain_name_does_not_let_a_list_in(
    project: Project, tmp_path: Path, include: str
) -> None:
    (tmp_path / "shared.mk").write_text("TEST_FILES ?=\n")
    project.write("config/own.mk", f"include {tmp_path}/shared.mk\n")
    if "rules" in include:
        project.write("build rules/tests.mk", "TEST_FILES ?=\n")
    project.write("Makefile", f"ifdef TEST_FILES\ninclude {include}\nendif\n{OWN_CHECK}")
    project.commit_all("makefile")
    _, out, err = _launch(project, "--record", env={"TEST_FILES": "tests/unit/test_far.py"})
    assert "files=[]" in out, out + err


@pytest.mark.parametrize("name", ["GNUmakefile", "makefile"])
def test_every_default_makefile_name_counts(project: Project, name: str) -> None:
    (project.root / "Makefile").unlink(missing_ok=True)
    project.write(name, "TEST_FILES ?=\n" + OWN_CHECK)
    project.commit_all("makefile")
    _, out, err = _launch(project, "--record", env={"TEST_FILES": "tests/unit/test_far.py"})
    assert "files=[]" in out, out + err


def test_a_makefile_with_a_space_in_its_name_does_not_let_a_list_in(project: Project) -> None:
    project.write("build rules/tests.mk", "ifdef TEST_FILES\nTEST_FILES ?=\nendif\n")
    project.write("Makefile", "include build\\ rules/tests.mk\n" + OWN_CHECK)
    project.commit_all("makefile")
    _, out, err = _launch(project, "--record", env={"TEST_FILES": "tests/unit/test_far.py"})
    assert "files=[]" in out, out + err


@pytest.mark.parametrize("condition", ["HARNESS_CHECK_LOCK_HELD", "ANYTHING_ELSE"])
def test_a_declaration_in_a_file_out_of_the_project_does_not_let_a_list_in(
    project: Project, tmp_path: Path, condition: str
) -> None:
    shared = tmp_path / "build"
    shared.mkdir()
    (shared / "python.mk").write_text("TEST_FILES ?=\n")
    where = f"ifdef {condition}\nBUILD_DIR := {shared}\n"  # nobody else can see the path
    include = where + "include $(BUILD_DIR)/python.mk\nendif\n"
    project.write("Makefile", include + OWN_CHECK)
    project.commit_all("makefile")
    _, out, err = _launch(project, "--record", env={"TEST_FILES": "tests/unit/test_far.py"})
    assert "files=[]" in out, out + err


def test_an_include_of_an_inactive_branch_is_never_run(project: Project) -> None:
    line = "ifdef OTHER\ninclude $(shell touch ran; echo own.mk)\nendif\n"
    project.write("Makefile", line + OWN_CHECK)
    project.commit_all("makefile")
    _launch(project, "--record", env={"TEST_FILES": "tests/unit/test_far.py"})
    assert not (project.root / "ran").exists()


def test_a_makefile_that_cannot_be_asked_does_not_let_a_list_in(project: Project) -> None:
    project.write("Makefile", "TEST_FILES ?=\n" + OWN_CHECK + "$(error no)\n")
    res = _launch(project, env={"TEST_FILES": "tests/unit/test_far.py"})
    assert "TEST_FILES is set" in res[1] + res[2]


def test_a_makefile_the_launcher_warns_about_runs_everything(project: Project) -> None:
    project.write("Makefile", "TEST_FILES ?=\n" + OWN_CHECK)  # no harness.mk
    project.commit_all("makefile")
    _, out, err = _launch(project, "--record", "--subset", "1.1.1")
    assert "files=[] cov=[]" in out
    assert "full suite" in out + err
    assert (project.root / ".git/harness-check.ok").exists()
