"""Tiered suite: which tests a subtask step runs (lib/_test_select.py), and
the partial green record that never stands for the full one.

Off by default: only a project whose Makefile declares an empty TEST_FILES has it. The
selection is the tests that the acceptance criteria of the whole task name, plus the ones
its closed subtasks and the current diff touch. Any doubt means the full suite.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import _green_seal
import pytest
from _status_out import next_step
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


def test_the_reruns_of_the_subtask_are_in_once_it_is_sealed(tiered: Plan) -> None:
    """The task gate left them out, so the steps after its plan gate have to run them."""
    spec = tiered.root / "docs/plan/phase-01-p01/1.1.2-s.md"
    lists = (
        "- migrates:\n  - tests/acceptance/test_1.1.1.py\n"
        f"- reruns:\n  - {_oracle('1.2.1')}\n- acceptance:"
    )
    spec.write_text(spec.read_text().replace("- acceptance:", lists))
    assert tiered.run_py("sync_plan.py").returncode == 0
    assert _files(tiered) == BASE  # before its plan gate they are red
    _put(tiered, _oracle("1.1.2"))
    _put(tiered, "progress/acceptance_1.1.2.sha256", "")
    assert _files(tiered) == sorted([*BASE, _oracle("1.1.2"), _oracle("1.2.1")])
    assert _oracle("1.2.1") not in _files(tiered, "1.1.3")
    (tiered.root / _oracle("1.2.1")).unlink()
    _full(tiered)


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


def test_the_subtask_being_closed_keeps_the_selection(tiered: Plan) -> None:
    """The close runs its check with the spec already done and nothing committed: what it
    touched is in the diff."""
    _put(tiered, _oracle("1.1.2"))
    _put(tiered, "tests/unit/test_m112.py")
    tiered.sub("1.1.2", "done").sync()
    assert _files(tiered) == sorted([*BASE, _oracle("1.1.2"), "tests/unit/test_m112.py"])


def test_two_subtasks_done_and_not_committed_run_everything(tiered: Plan) -> None:
    for sid in ("1.1.2", "1.1.3"):
        _put(tiered, _oracle(sid))
        tiered.sub(sid, "done")
    tiered.sync()
    assert "no close commit" in _full(tiered)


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


@pytest.mark.parametrize("folder", ["harness", "venv", "node_modules"])
def test_an_ignored_test_in_a_folder_of_any_name_runs_everything(tiered: Plan, folder: str) -> None:
    (tiered.root / ".git/info/exclude").write_text("test_mine.py\n")
    _put(tiered, f"tests/unit/{folder}/test_mine.py")
    assert "test_mine.py" in _fresh(tiered)


@pytest.mark.parametrize("folder", ["harness", "site-packages"])
def test_an_ignored_test_out_of_the_test_tree_runs_everything(tiered: Plan, folder: str) -> None:
    (tiered.root / ".git/info/exclude").write_text("test_mine.py\n")
    _put(tiered, f"src/app/{folder}/test_mine.py")
    assert f"src/app/{folder}/test_mine.py" in _fresh(tiered)


def test_a_virtualenv_mark_does_not_hide_the_tests_beside_it(tiered: Plan) -> None:
    (tiered.root / ".git/info/exclude").write_text("test_mine.py\npyvenv.cfg\n")
    _put(tiered, "src/app/pyvenv.cfg", "home = /usr/bin\n")
    _put(tiered, "src/app/test_mine.py")
    assert "src/app/test_mine.py" in _fresh(tiered)


def test_ignored_files_no_test_reads_keep_the_selection(tiered: Plan) -> None:
    ignored = "__pycache__/\n.venv/\nenv/\nbuild/\n/harness/\n"
    (tiered.root / ".git/info/exclude").write_text(ignored)
    _put(tiered, "env/pyvenv.cfg", "home = /usr/bin\n")
    _put(tiered, "env/lib/python3.12/site-packages/pkg/test_pkg.py")
    _put(tiered, "build/lib/app/test_app.py")
    _put(tiered, "harness/test_toolkit.py")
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


def test_only_the_python_template_declares_it() -> None:
    text = (TOOLKIT / "templates/Makefile").read_text()
    assert "\nTEST_FILES :=\n" in text
    assert "TEST_FILES" not in (TOOLKIT / "templates-c/Makefile").read_text()


def test_turned_off_as_the_template_says_no_variable_shortens_a_run(project: Project) -> None:
    text = (TOOLKIT / "templates/Makefile").read_text()
    assert "delete this line and the TEST_FILES of the" in text
    off = text.replace("\nTEST_FILES :=\n", "\n").replace(" $(TEST_FILES)", "")
    assert "$(TEST_FILES)" not in off
    env = {**os.environ, "TEST_FILES": "tests/unit/test_far.py"}
    for makefile in (off, text):  # nor does it while it is on
        project.write("Makefile", makefile)
        res = subprocess.run(
            ["make", "-n", "test"], cwd=project.root, env=env, text=True, capture_output=True,
            check=True,
        )  # fmt: skip
        assert "pytest" in res.stdout and "test_far" not in res.stdout


def test_the_python_template_passes_the_list_on(tiered: Plan) -> None:
    text = (TOOLKIT / "templates/Makefile").read_text()
    _put(tiered, "Makefile", text)
    _commit(tiered, "makefile")
    assert _files(tiered) == BASE


def test_an_inherited_value_does_not_turn_a_declared_one_off(tiered: Plan) -> None:
    res = _select(tiered, env={"TEST_FILES": "tests/unit/test_far.py"})
    assert res.stdout.splitlines() == BASE


def test_the_steps_of_a_subtask_ask_for_it() -> None:
    """Every other step keeps the full check: only these calls carry a task."""
    text = (TOOLKIT / "lib/review_with_codex.sh").read_text()
    for call in ('run_check_reusing "$CHECK_LOG" "$SUBSET" ;;',
                 'run_check_recorded "$CHECK_LOG" "$SUBSET" ;;',
                 'run_check_assuming "$ASSUME_LOG" "$ASSUME" "$SUBSET"\n',
                 'run_check_assuming "$REPLAN_LOG" "$REPLAN_TARGET" "$SUBSET"\n',
                 'run_check_tolerating "$log" "$target" "$files" "$SUBSET"; rc=$?',
                 'run_check_tolerating "$log" "$REPLAN_TARGET" "$files" "$SUBSET"; rc=$?',
                 'run_check_reusing "$log" "$(subset_of "$id")"; then'):  # fmt: skip
        assert call in text, call
    # The PR barrier and the PR after a close.
    assert text.count('run_check_recorded "$log"') == 2
    hook = (TOOLKIT / "agents/implementer.md").read_text()
    assert "run_check.sh --record --reuse --subset current" in hook


def _current(plan: Plan) -> tuple[int, str]:
    script = str(TOOLKIT / "lib/_test_select.py")
    res = subprocess.run(
        ["python3", script, "current"], cwd=plan.root, text=True, capture_output=True, check=False
    )
    return res.returncode, res.stdout.strip()


def test_the_subtask_in_progress_is_the_current_one(tiered: Plan) -> None:
    assert _current(tiered) == (0, "1.1.2")
    tiered.sub("1.1.3", "in_progress").sync()
    assert _current(tiered) == (1, "")  # two: nobody can say which
    tiered.sub("1.1.2", "done").sub("1.1.3", "pending").sync()
    assert _current(tiered) == (1, "")
    (tiered.root / "feature_list.json").write_text("{")
    assert _current(tiered) == (1, "")


def test_claude_cannot_write_that_a_task_close_was_red(project: Project) -> None:
    target = project.root / ".git/harness-gate-runs/task-close-red_1.1"
    assert project.run("guard_write.sh", write_payload(target)).returncode == BLOCKED
    for command in (
        f"echo x > {target}",
        "git rev-parse HEAD > .git/harness-gate-runs/task-close-red_1.1",
        f"cp /tmp/x {target}",
    ):
        res = project.run("guard_bash.sh", bash_payload(command))
        assert res.returncode == BLOCKED, command


# ── the only way to a partial task gate: a red task-close of that task ───────


RUNS = ".git/harness-gate-runs"
SUMMARY = "── 9. Summary ──"
END = f"{SUMMARY}\n  \x1b[0;32m[OK]\x1b[0m    Harness invariants OK."
RAN = "=== 1 failed, 20 passed in 2.31s ==="
CHECKED = 'close_red_note {0} {1} log "$(test_select commit)"'
NOTE = CHECKED + "; close_note_keep {0}"  # the reviewer ended, with a verdict


def _note(
    plan: Plan, call: str, env: dict[str, str] | None = None, log: str = f"{RAN}\n{END}"
) -> tuple[int, str]:
    """<call> with the functions of the gate script, as it defines them."""
    text = (TOOLKIT / "lib/review_with_codex.sh").read_text()
    body = text[text.index("test_select() {") : text.index("# $1 = log file, $2 = target (roadmap")]
    (plan.root / ".git/log").write_text(f"lint\n{log}\n")
    script = (
        f'set -uo pipefail\nHARNESS_DIR="{TOOLKIT / "lib"}"\n. "$HARNESS_DIR/_colors.sh"\n'
        f'. "$HARNESS_DIR/_clean_env.sh"\n{body}\n{call.replace(" log ", " .git/log ")}\n'
    )
    base = {k: v for k, v in os.environ.items() if not k.startswith("HARNESS_")}
    res = subprocess.run(
        ["bash", "-c", script], cwd=plan.root, env={**base, **(env or {})}, text=True,
        capture_output=True, check=False,
    )  # fmt: skip
    return res.returncode, res.stdout + res.stderr


def _red(plan: Plan, tid: str = "1.1") -> bool:
    return plan.run_py("_test_select.py", "red-close", tid).returncode == 0


@pytest.fixture
def noted(tiered: Plan) -> Plan:
    """The task-close of 1.1 had a red check on the last commit."""
    (tiered.root / RUNS).mkdir()
    assert not _red(tiered)
    assert _note(tiered, NOTE.format("1.1", 2)) == (0, "")
    assert _red(tiered)
    return tiered


def test_a_red_task_close_counts_for_its_own_task(noted: Plan) -> None:
    assert not _red(noted, "1.2")
    _commit(noted, "later work")
    assert _red(noted)


@pytest.mark.parametrize("red", [True, False])
def test_a_test_the_task_removed_does_not_close_the_way_out(tiered: Plan, red: bool) -> None:
    """The red full check ran on a commit without it, so it is no doubt; before, it is."""
    (tiered.root / RUNS).mkdir()
    _git(tiered.root, "rm", "-q", "tests/unit/test_m111.py")
    _commit(tiered, "chore: later")
    if red:
        assert _note(tiered, NOTE.format("1.1", 2)) == (0, "")
        assert "tests/unit/test_m111.py" not in _files(tiered)
        (tiered.root / BASE[0]).unlink()  # one that goes now is a doubt all the same
        assert BASE[0] in _full(tiered)
    else:
        assert "tests/unit/test_m111.py" in _full(tiered)


def test_a_test_removed_after_the_red_check_is_a_doubt(noted: Plan) -> None:
    _git(noted.root, "rm", "-q", "tests/unit/test_m111.py")
    _commit(noted, "chore: later")
    assert _red(noted)
    assert "tests/unit/test_m111.py" in _full(noted)


@pytest.mark.parametrize("rc", [0, 2])
def test_a_reviewer_that_died_leaves_nothing_to_go_by(noted: Plan, rc: int) -> None:
    """The verdict there is older than the check, and does not name what broke."""
    assert _note(noted, CHECKED.format("1.1", rc)) == (0, "")
    assert not _red(noted)
    _finished(noted).verdict("task_close_1.1.md", "CHANGES_REQUESTED")
    step = _failed_pr(noted, RED_PR)
    assert "does not count" in step and "task-close 1.1" in step and GAPS not in step


def test_a_makefile_that_is_a_link_to_a_note_is_no_note(tiered: Plan) -> None:
    (tiered.root / RUNS).mkdir()
    _put(tiered, "progress/settings.md", "# ours\n")
    (tiered.root / "settings.mk").symlink_to("progress/settings.md")
    _put(tiered, "Makefile", "include settings.mk\n" + TIERED)
    _commit(tiered, "makefile")
    assert tiered.run_py("_test_select.py", "commit").returncode == 0
    _put(tiered, "progress/settings.md", "export BROKEN := 1\n")
    assert tiered.run_py("_test_select.py", "commit").returncode == 1


@pytest.mark.parametrize("before", [True, False])
def test_in_manual_mode_the_note_waits_for_a_new_verdict(tiered: Plan, before: bool) -> None:
    """The human runs the reviewer later, or never."""
    (tiered.root / RUNS).mkdir()
    verdict = "progress/task_close_1.1.md"
    if before:
        tiered.verdict("task_close_1.1.md", "CHANGES_REQUESTED")
    manual = CHECKED.format("1.1", 2) + f"; close_note_keep 1.1 {verdict}"
    assert _note(tiered, manual) == (0, "")
    assert not _red(tiered)
    tiered.verdict("task_close_1.1.md", "PLAN_APPROVED")  # of another gate
    assert not _red(tiered)
    text = "**Verdict:** CHANGES_REQUESTED\n\nnew round\n"
    _put(tiered, verdict, text)
    assert _red(tiered)
    (tiered.root / verdict).unlink()
    assert not _red(tiered)


def test_a_green_task_close_ends_it(noted: Plan) -> None:
    _note(noted, NOTE.format("1.1", 0))
    assert not _red(noted)


def test_a_check_of_somebody_else_says_nothing(noted: Plan) -> None:
    env = {"HARNESS_CHECK_CMD": "x"}
    _note(noted, NOTE.format("1.1", 0), env)
    assert _red(noted)
    _note(noted, NOTE.format("1.2", 1), env)
    assert not _red(noted, "1.2")


@pytest.mark.parametrize(
    "how", ["edited", "new", "staged", "hidden", "ignored", "deep", "notes", "include", "moved"]
)
def test_a_red_check_of_uncommitted_work_does_not_count(noted: Plan, how: str) -> None:
    call = NOTE.format("1.1", 2)
    if how == "moved":  # the tree changed while the check ran
        call = 'was="$(test_select commit)"; echo x > src.py; '
        call += 'close_red_note 1.1 2 log "$was"; close_note_keep 1.1'
    elif how == "hidden":
        _git(noted.root, "update-index", "--assume-unchanged", BASE[0])
    else:
        places = {
            "deep": "src/app/harness/test_red.py",
            "notes": "progress/test_red.py",
            "include": "progress/settings.inc",
        }
        new = places.get(how, "tests/unit/test_red.py")
        rel = BASE[0] if how in ("edited", "staged") else new
        _put(noted, rel, "def test_red() -> None:\n    assert False\n")
        if how == "staged":
            _git(noted.root, "add", "-A")
        if how in ("ignored", "deep"):
            (noted.root / ".git/info/exclude").write_text("test_red.py\n")
    rc, out = _note(noted, call)
    assert rc == 0 and "not committed" in out
    assert not _red(noted)


@pytest.mark.parametrize(
    "log",
    [
        "make check: timed out",
        RAN,
        f"TEST_JOBS must be auto\n{END}",
        f"Found 2 errors in 1 file (checked 5 source files)\n{END}",
        f"=== 30 passed in 2.0s ===\nFAIL progress/history.md missing\n{SUMMARY}",
        f"FAILED tests/a.py::printed\n=== 30 passed in 2.0s ===\n{END}",
        f"{RAN}\n{SUMMARY}\n[FAIL] 1",
        f"{END}\n{RAN}\n{SUMMARY}\n[FAIL] 1",
    ],
)
def test_a_check_red_for_no_test_does_not_count(noted: Plan, log: str) -> None:
    """A lock timeout, no flock, a test target that refuses to start, green tests with lint or
    an invariant red: the subtasks' own checks run those whole, so no regression hides there."""
    rc, out = _note(noted, NOTE.format("1.1", 2), log=log)
    assert rc == 0 and "its log shows no failed test" in out
    assert not _red(noted)
    assert f'echo "{SUMMARY}' in (TOOLKIT / "lib/check.sh").read_text()


@pytest.mark.parametrize(
    "line",
    ["\x1b[31m1 failed\x1b[0m, 2 passed in 3.1s",
     "=== 30 passed, 1 error in 2.31s ===",
     "Coverage failure: total of 70 is less than fail-under=80",
     "2 errors in 0.31s"],
)  # fmt: skip
def test_every_way_the_tests_say_they_are_red_counts(tiered: Plan, line: str) -> None:
    (tiered.root / RUNS).mkdir()
    assert _note(tiered, NOTE.format("1.1", 2), log=f"{line}\n{END}") == (0, "")
    assert _red(tiered)


def test_the_notes_of_the_session_are_no_uncommitted_work(tiered: Plan) -> None:
    (tiered.root / RUNS).mkdir()
    _put(tiered, "progress/current.md", "notes\n")
    _note(tiered, NOTE.format("1.1", 2))
    assert _red(tiered)


@pytest.mark.parametrize("text", ["", "HEAD\n", "0" * 40 + "\n", "other branch"])
def test_a_record_of_no_commit_of_the_branch_does_not_count(noted: Plan, text: str) -> None:
    if text == "other branch":
        made = ("commit-tree", "HEAD^{tree}", "-m", "x")
        ident = ("-c", "user.name=t", "-c", "user.email=t@t")
        text = subprocess.run(
            ["git", *ident, *made], cwd=noted.root, text=True, capture_output=True, check=True
        ).stdout
    (noted.root / RUNS / "task-close-red_1.1").write_text(text)
    assert not _red(noted)


def test_a_project_that_does_not_declare_it_keeps_no_record(tiered: Plan) -> None:
    (tiered.root / RUNS).mkdir()
    _put(tiered, "Makefile", "-include $(wildcard config/*.mk)\nverify:\n\t@true\n")
    _commit(tiered, "makefile")
    assert _note(tiered, NOTE.format("1.1", 2)) == (0, "")
    assert list((tiered.root / RUNS).iterdir()) == []


# ── make status after the last close, with the full suite red ────────────────


RED_PR = "check red after the close commit"


def _failed_pr(plan: Plan, reason: str) -> str:
    """NEXT STEP when the PR of the finished task 1.1 did not go through."""
    for args in (("begin", "pr", "1.1", "1"), ("end", "pr", "1.1", "1", "fail", reason)):
        assert plan.run_py("_resume.py", *args).returncode == 0
    res = plan.run_py("plan_status.py")
    assert res.returncode == 0, res.stdout + res.stderr
    return next_step(res.stdout)


def _finished(tiered: Plan) -> Plan:
    tiered.sub("1.1.2", "done").sub("1.1.3", "done").sync()
    return tiered


@pytest.mark.parametrize("reason", [RED_PR, "no green check for this exact state"])
def test_a_red_suite_after_the_last_close_leads_to_the_task_close(
    tiered: Plan, reason: str
) -> None:
    step = _failed_pr(_finished(tiered), reason)
    assert "task-close 1.1" in step and "retry the PR" not in step


GAPS = "fix the gaps of task 1.1"


def test_the_gaps_of_a_red_task_close_are_repaired(noted: Plan) -> None:
    _finished(noted).verdict("task_close_1.1.md", "CHANGES_REQUESTED")
    assert GAPS in _failed_pr(noted, RED_PR)


def test_gaps_of_an_older_green_check_do_not_hide_the_red_one(tiered: Plan) -> None:
    _finished(tiered).verdict("task_close_1.1.md", "CHANGES_REQUESTED")
    step = _failed_pr(tiered, RED_PR)
    assert "task-close gate: " in step and GAPS not in step


def test_gaps_found_by_a_green_task_close_after_the_red_pr_are_repaired(noted: Plan) -> None:
    """The PR was red for a passing reason; the task-close is green, and has gaps."""
    _note(_finished(noted), NOTE.format("1.1", 0))
    noted.verdict("task_close_1.1.md", "CHANGES_REQUESTED")
    assert GAPS in _failed_pr(noted, RED_PR)
    assert not _red(noted)  # its new subtask has the ordinary, full, task gate


def test_a_red_pr_makes_every_older_task_close_void(noted: Plan) -> None:
    """The repair was not enough: its verdict says nothing of what is red now."""
    _finished(noted).verdict("task_close_1.1.md", "CHANGES_REQUESTED")
    rc, out = _note(noted, "red_pr_next 1.1")
    assert rc == 0 and "task-close 1.1" in out and not _red(noted)
    step = _failed_pr(noted, RED_PR)
    assert "task-close gate: " in step and GAPS not in step


def test_a_red_check_that_does_not_count_asks_for_the_task_close_again(noted: Plan) -> None:
    _put(noted, BASE[0], "def test_red() -> None:\n    assert False\n")
    _note(noted, NOTE.format("1.1", 2))
    _finished(noted).verdict("task_close_1.1.md", "CHANGES_REQUESTED")
    step = _failed_pr(noted, RED_PR)
    assert "does not count" in step and "task-close 1.1" in step and GAPS not in step


def test_any_other_failed_pr_is_retried(tiered: Plan) -> None:
    assert "retry the PR of 1.1" in _failed_pr(_finished(tiered), "could not push")


def test_a_closed_task_retries_its_pr(tiered: Plan) -> None:
    _finished(tiered).verdict("task_close_1.1.md", "TASK_CLOSE_APPROVED")
    assert "retry the PR of 1.1" in _failed_pr(tiered, RED_PR)


@pytest.mark.parametrize("include", ["", "-include $(wildcard config/*.mk)\n"])
def test_without_the_declaration_a_red_pr_is_retried_as_before(tiered: Plan, include: str) -> None:
    _put(tiered, "Makefile", f"{include}verify:\n\t@true\n")
    step = _failed_pr(_finished(tiered), RED_PR)
    assert f"retry the PR of 1.1 (last attempt: {RED_PR})" in step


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


# ── what the task-close adds: the tests `make test` leaves out ───────────────


SELECT = "TEST_SELECT := not integration and not e2e\n"
MARKED = """test-integration:
\tpytest -m integration
test-e2e:
\tpytest -m e2e
"""
SELECTED = TIERED.replace("pytest ", 'pytest -m "$(TEST_SELECT)" ')
BOTH = ["test-integration", "test-e2e"]


def _left_out(
    plan: Plan, makefile: str, env: dict[str, str] | None = None
) -> tuple[int, list[str]]:
    _put(plan, "Makefile", makefile)
    res = subprocess.run(
        ["python3", str(TOOLKIT / "lib/_test_select.py"), "left-out"],
        cwd=plan.root, env={**os.environ, **(env or {})}, text=True, capture_output=True,
        check=False,
    )  # fmt: skip
    return res.returncode, res.stdout.splitlines()


@pytest.mark.parametrize(
    ("select", "expected"),
    [
        ("not integration and not e2e", BOTH),
        ("not (integration or e2e)", BOTH),
        ("not e2e", ["test-e2e"]),
        ("not integration and not slow", ["test-integration"]),
        ("not slow", []),
        ("not (integration and e2e)", ["test-e2e"]),  # the tests with both markers
        ("unit", BOTH),
        ("", []),
        ("not e2e(kind=1)", BOTH),  # nothing here can read it: both run
    ],
)
def test_the_tests_make_test_leaves_out(tiered: Plan, select: str, expected: list[str]) -> None:
    makefile = f"TEST_SELECT := {select}\n{SELECTED}{MARKED}"
    assert _left_out(tiered, makefile) == (0, expected)


def test_the_python_template_leaves_both_out(tiered: Plan) -> None:
    text = (TOOLKIT / "templates/Makefile").read_text()
    assert _left_out(tiered, text) == (0, BOTH)


def test_nothing_is_left_out_without_the_selection(tiered: Plan) -> None:
    """`make test` runs every test already, whatever the environment says."""
    env = {"TEST_SELECT": "not e2e"}
    assert _left_out(tiered, TIERED + MARKED, env) == (0, [])


def test_nothing_is_added_when_the_tiered_suite_is_off(tiered: Plan) -> None:
    off = SELECTED.replace("TEST_FILES ?=\n", "").replace("$(TEST_FILES)", "")
    assert _left_out(tiered, SELECT + off + MARKED) == (0, [])


def test_a_c_project_adds_nothing(tiered: Plan) -> None:
    assert _left_out(tiered, (TOOLKIT / "templates-c/Makefile").read_text()) == (0, [])


def test_a_makefile_nobody_can_ask_adds_nothing_when_off(tiered: Plan) -> None:
    broken = "ifneq ($(MAKECMDGOALS),check)\n$(error only check)\nendif\n"
    assert _left_out(tiered, broken + SELECT + "check:\n\ttrue\n") == (0, [])


def test_what_verify_already_runs_is_not_run_twice(tiered: Plan) -> None:
    makefile = SELECT + SELECTED.replace("verify: test", "verify: test test-integration") + MARKED
    assert _left_out(tiered, makefile) == (0, ["test-e2e"])


def test_a_marker_without_its_target_is_said(tiered: Plan) -> None:
    only = MARKED[: MARKED.index("test-e2e")]
    rc, out = _left_out(tiered, SELECT + SELECTED + only)
    assert rc == FULL
    assert "test-e2e" in out[0] and "test-integration" not in out[0]


def test_a_target_without_a_recipe_is_said(tiered: Plan) -> None:
    """Make takes a .PHONY name alone as a target with nothing to do: green, and no test ran."""
    only = MARKED[: MARKED.index("test-e2e")]
    rc, out = _left_out(tiered, ".PHONY: test-e2e\n" + SELECT + SELECTED + only)
    assert rc == FULL
    assert "test-e2e" in out[0]


@pytest.mark.parametrize(
    "line",
    ["test: TEST_SELECT := not e2e\n",
     "ifdef CI\nTEST_SELECT := not e2e\nendif\n",
     "test: export TEST_SELECT = not e2e\n"],
)  # fmt: skip
def test_a_selection_out_of_sight_of_make_counts(tiered: Plan, line: str) -> None:
    """Of one target, or under a condition: nothing says it holds in the check, so it does."""
    assert _left_out(tiered, SELECTED + line + MARKED) == (0, ["test-e2e"])


def test_an_inherited_selection_is_not_the_project_s(tiered: Plan) -> None:
    makefile = "TEST_SELECT ?=\n" + SELECTED + MARKED
    assert _left_out(tiered, makefile, {"TEST_SELECT": "not e2e"}) == (0, [])


def test_a_step_of_verify_that_makes_the_target_runs_it(tiered: Plan) -> None:
    steps = "verify: test\n\t@$(MAKE) --no-print-directory test-e2e\n"
    makefile = SELECT + SELECTED.replace("verify: test\n", steps) + MARKED
    assert _left_out(tiered, makefile) == (0, ["test-integration"])


def test_a_python_project_may_have_no_pyproject(tiered: Plan) -> None:
    (tiered.root / "pyproject.toml").unlink()
    assert _left_out(tiered, SELECT + SELECTED + MARKED) == (0, BOTH)
    assert _left_out(tiered, "TESTS := tests\n" + SELECT + SELECTED + MARKED) == (0, BOTH)


def test_a_python_project_may_have_a_variable_named_tests(tiered: Plan) -> None:
    assert _left_out(tiered, "TESTS := tests\n" + SELECT + SELECTED + MARKED) == (0, BOTH)


@pytest.mark.parametrize(
    "command",
    ["$(MAKE) -C front", "$(MAKE) --no-print-directory -C front",
     "$(MAKE) --directory=front", "cd front && $(MAKE) --no-print-directory",
     "$(MAKE) -sf front/Makefile", "$(MAKE) -sC front", "$(MAKE) -f front/Makefile",
     "$(MAKE) --makefile=front/Makefile"],
)  # fmt: skip
def test_the_same_target_of_another_folder_is_another_one(tiered: Plan, command: str) -> None:
    _put(tiered, "front/Makefile", "test-e2e:\n\tnpm test\n")
    steps = f"verify: test\n\t@{command} test-e2e\n"
    makefile = SELECT + SELECTED.replace("verify: test\n", steps) + MARKED
    assert _left_out(tiered, makefile) == (0, BOTH)


def test_with_nothing_left_out_no_recipe_is_looked_at(tiered: Plan) -> None:
    """Make runs the lines with $(MAKE) even in a dry run: they may prepare a database."""
    steps = "verify:\n\t@touch prepared; $(MAKE) test\n"
    makefile = SELECTED.replace("verify: test\n", steps) + MARKED
    assert _left_out(tiered, makefile) == (0, [])
    assert not (tiered.root / "prepared").exists()


def test_a_declaration_in_an_include_is_seen_when_make_does_not_answer(tiered: Plan) -> None:
    """Not silence: the task-close says why it cannot tell."""
    _put(tiered, "own.mk", "TEST_FILES :=\n" + SELECT)
    broken = "include own.mk\nifneq ($(MAKECMDGOALS),check)\n$(error only check)\nendif\n"
    rc, out = _left_out(tiered, broken + "check:\n\ttrue\n")
    assert rc == FULL and "make cannot say" in out[0]


def test_the_same_recipe_is_no_proof_that_verify_ran_the_marker(tiered: Plan) -> None:
    run = "\t./run-unit-integration-e2e\n"
    makefile = (
        f"TEST_FILES :=\n{SELECT}verify: test\ntest: export WHAT := unit\ntest:\n{run}"
        f"test-integration:\n{run}test-e2e:\n{run}"
    )
    assert _left_out(tiered, makefile) == (0, BOTH)


def test_a_conditional_declaration_still_adds_them(tiered: Plan) -> None:
    """In doubt a subtask runs every test of `make test`: these are still left out of it."""
    under = "ifeq ($(MAKECMDGOALS),verify)\nTEST_FILES :=\nendif\n"
    makefile = under + SELECT + SELECTED.replace("TEST_FILES ?=\n", "") + MARKED
    assert _left_out(tiered, makefile) == (0, BOTH)


def test_only_the_task_close_adds_them() -> None:
    text = (TOOLKIT / "lib/review_with_codex.sh").read_text()
    assert text.count("--left-out") == 1
    call = '[ "$PHASE" != "task-close" ] || run_left_out "$CHECK_LOG"'
    assert text.count('run_left_out "$') == 1 and call in text


def test_a_red_left_out_test_opens_the_way_out(tiered: Plan) -> None:
    """The check itself is green: the failure is in the part after it, whose output may
    hold anything, a summary of check.sh too."""
    (tiered.root / RUNS).mkdir()
    log = f"=== 20 passed in 2.0s ===\n{END}\nLEFT-OUT TESTS: make test-e2e\n{SUMMARY}\n{RAN}"
    assert _note(tiered, NOTE.format("1.1", 1), log=log) == (0, "")
    assert _red(tiered)


def test_left_out_tests_that_cannot_start_do_not_count(tiered: Plan) -> None:
    (tiered.root / RUNS).mkdir()
    log = f"=== 20 passed in 2.0s ===\n{END}\nLEFT-OUT TESTS: make test-e2e\ndocker: not found"
    rc, out = _note(tiered, NOTE.format("1.1", 1), log=log)
    assert rc == 0 and "its log shows no failed test" in out
    assert not _red(tiered)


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


def test_an_inherited_selection_never_shrinks_a_check(project: Project) -> None:
    show = "check:\n\t@echo select=[$(TEST_SELECT)]\n"
    project.write("Makefile", "TEST_FILES :=\nTEST_SELECT ?=\n" + show)
    project.commit_all("makefile")
    _, out, err = _launch(project, env={"TEST_SELECT": "not e2e"})
    assert "select=[]" in out and "TEST_SELECT is set" in out + err
    project.write("Makefile", show)  # the tiered suite off: as before
    project.commit_all("off")
    _, out, err = _launch(project, env={"TEST_SELECT": "mine"})
    assert "select=[mine]" in out and "TEST_SELECT is set" not in out + err
    project.write("own.mk", "")
    project.write("Makefile", "WHERE := .\ninclude $(WHERE)/own.mk\n" + show)
    project.commit_all("an include nobody can follow")
    _, out, err = _launch(project, env={"TEST_SELECT": "mine"})
    assert "select=[mine]" in out and "TEST_SELECT is set" not in out + err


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
