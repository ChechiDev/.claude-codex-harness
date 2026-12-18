"""Python profile: tests in parallel (pytest-xdist, `-n $(TEST_JOBS)`) for NEW projects.

Fast contract tests on the shipped files: templates/Makefile runs the three test
targets with `-n $(TEST_JOBS)` (default auto, TEST_JOBS=0 = serial) and measures
coverage with pytest-cov (which follows the xdist workers; `coverage run` does not),
the profile's pyproject declares pytest-xdist, and the root conftest keeps its
empty-run rule under xdist. The behaviour on a real installed project (coverage of
code that only a worker runs) is in test_python_profile_v4_e2e.py.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from conftest import TOOLKIT

PYPROJECT = TOOLKIT / "skills" / "py-style" / "assets" / "pyproject.toml"
ROOT_CONFTEST = TOOLKIT / "skills" / "py-pytest" / "assets" / "root_conftest.py"
MAKEFILE = TOOLKIT / "templates" / "Makefile"
BASES = TOOLKIT / "templates" / "_bases" / "makefile-guard"
TARGETS = ("test", "test-integration", "test-e2e")


def _dry_run(*args: str) -> str:
    res = subprocess.run(
        ["make", "-n", "--no-print-directory", "-f", str(MAKEFILE), *args],
        cwd=TOOLKIT, capture_output=True, text=True, check=True,
        env={k: v for k, v in os.environ.items() if k != "TEST_JOBS"},
    )  # fmt: skip
    return res.stdout


# ── pyproject ────────────────────────────────────────────────────────────────


def test_the_profile_declares_pytest_xdist_for_dev() -> None:
    dev = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["dependency-groups"]["dev"]
    names = {re.split(r"[=<>!~\[;]", d, maxsplit=1)[0] for d in dev}
    assert "pytest-xdist" in names
    assert "pytest-cov" in names  # the coverage that follows the workers


# ── Makefile ─────────────────────────────────────────────────────────────────


def test_test_jobs_defaults_to_auto_and_is_documented() -> None:
    text = MAKEFILE.read_text(encoding="utf-8")
    assert "TEST_JOBS ?= auto" in text.splitlines()
    assert "TEST_JOBS=0" in text  # the documented way back to a serial run


@pytest.mark.parametrize("target", TARGETS)
def test_every_test_target_runs_in_parallel_by_default(target: str) -> None:
    recipe = _dry_run(target)
    assert re.search(r"uv run pytest -n auto\b", recipe), recipe


@pytest.mark.parametrize("target", TARGETS)
def test_test_jobs_zero_runs_serially(target: str) -> None:
    recipe = _dry_run(target, "TEST_JOBS=0")
    assert re.search(r"uv run pytest -n 0\b", recipe), recipe


def test_make_test_measures_coverage_with_pytest_cov() -> None:
    recipe = _dry_run("test")
    # `coverage run -m pytest` measures the controller only: the workers are lost.
    assert "coverage run" not in recipe
    assert "--cov --cov-config=pyproject.toml --cov-report=" in recipe
    # pytest-cov's own copy of the threshold is off: [tool.coverage.report] stays the
    # single source, applied by `coverage report` as before.
    assert "--cov-fail-under=0" in recipe
    assert "coverage report --rcfile=pyproject.toml" in recipe
    # Every run measures afresh: a previous run's data is never reported.
    erase = recipe.index("c.config.parallel = True; c.erase()")
    assert erase < recipe.index("uv run pytest")


@pytest.mark.parametrize("target", ["test-integration", "test-e2e"])
def test_integration_and_e2e_stay_without_coverage(target: str) -> None:
    assert "--cov" not in _dry_run(target)


# A fake `uv` that records its calls: an invalid TEST_JOBS must stop before any.
FAKE_UV = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$(dirname "$0")/calls"
exit 0
"""


def _make_with_fake_uv(tmp: Path, target: str, jobs: str) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp / "fakebin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text(FAKE_UV)
    uv.chmod(0o755)
    return subprocess.run(
        ["make", "--no-print-directory", "-f", str(MAKEFILE), target], cwd=tmp,
        env={**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
             "TEST_JOBS": jobs},
        capture_output=True, text=True, check=False,
    )  # fmt: skip


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize(
    "jobs",
    [
        "auto --deselect tests/acceptance/test_1.py",
        "0 -k nothing",
        "-1",
        "auto;true",
        "",
        "$(shell touch pwned)auto",
    ],
    ids=["deselect", "keyword", "negative", "shell", "empty", "make-function"],
)
def test_an_invalid_test_jobs_from_the_environment_is_refused(
    tmp_path: Path, target: str, jobs: str
) -> None:
    res = _make_with_fake_uv(tmp_path, target, jobs)
    assert res.returncode != 0, res.stdout
    assert "TEST_JOBS" in res.stdout + res.stderr
    assert not (tmp_path / "fakebin" / "calls").exists(), "pytest ran anyway"
    assert not (tmp_path / "pwned").exists(), "make expanded the inherited value"


@pytest.mark.parametrize("jobs", ["auto", "logical", "0", "4"])
def test_a_valid_test_jobs_reaches_pytest(tmp_path: Path, jobs: str) -> None:
    res = _make_with_fake_uv(tmp_path, "test-e2e", jobs)
    assert res.returncode == 0, res.stdout + res.stderr
    calls = (tmp_path / "fakebin" / "calls").read_text()
    assert f"run pytest -n {jobs} -m e2e" in calls


ERASE_FAILS_UV = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$(dirname "$0")/calls"
case "$*" in "run python -c import coverage"*) exit 1 ;; esac
exit 0
"""


def test_a_failed_coverage_erase_is_red_but_the_tests_still_run(tmp_path: Path) -> None:
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text(ERASE_FAILS_UV)
    uv.chmod(0o755)
    res = subprocess.run(
        ["make", "--no-print-directory", "-f", str(MAKEFILE), "test"], cwd=tmp_path,
        env={**{k: v for k, v in os.environ.items() if k != "TEST_JOBS"},
             "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert res.returncode != 0, res.stdout
    assert "coverage erase failed" in res.stdout + res.stderr
    calls = (bin_dir / "calls").read_text()
    assert "run pytest -n auto" in calls  # the tests ran: their failures still show
    assert "run coverage report" not in calls  # no report from stale data


def test_the_harness_block_is_still_the_current_managed_base() -> None:
    # The upgrade manages only the harness block (fragment makefile-guard): the test
    # targets are the project's, so installed projects see no change and no migration.
    text = MAKEFILE.read_text(encoding="utf-8")
    current = (BASES / "3").read_text(encoding="utf-8")
    assert current.strip() in text


# ── root conftest: the empty-run rule under xdist ───────────────────────────

PROJECT_INI = """[pytest]
addopts = --strict-markers -p no:cacheprovider
markers =
    unit: unit
    integration: integration
    e2e: e2e
"""


def _project(tmp: Path) -> Path:
    (tmp / "pytest.ini").write_text(PROJECT_INI)
    (tmp / "conftest.py").write_text(ROOT_CONFTEST.read_text(encoding="utf-8"))
    unit = tmp / "tests" / "unit"
    unit.mkdir(parents=True)
    (unit / "test_a.py").write_text(
        "import pytest\n\n\n@pytest.mark.unit\ndef test_a() -> None:\n    assert True\n"
    )
    e2e = tmp / "tests" / "e2e"
    e2e.mkdir()
    (e2e / "test_b.py").write_text(
        "import pytest\n\n\n@pytest.mark.e2e\ndef test_b() -> None:\n    assert True\n"
    )
    return tmp


def _pytest(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *args], cwd=root,
        env={**env, "REQUIRE_SELECTED_TESTS": "1"},
        capture_output=True, text=True, check=False, timeout=120,
    )  # fmt: skip


JOBS = [("-n", "2"), ("-n", "0"), ("-p", "no:xdist")]
JOB_IDS = ["xdist", "n0", "no-xdist"]


@pytest.mark.parametrize("jobs", JOBS, ids=JOB_IDS)
@pytest.mark.parametrize(
    "select", [("-k", "typo"), ("-m", "integration and not e2e and unit")], ids=["k", "m"]
)
def test_a_run_emptied_by_mistake_is_red(
    tmp_path: Path, jobs: tuple[str, str], select: tuple[str, str]
) -> None:
    res = _pytest(_project(tmp_path), *jobs, *select)
    assert res.returncode == 1, res.stdout + res.stderr
    assert "deselected that make test must run" in res.stdout


@pytest.mark.parametrize("jobs", JOBS, ids=JOB_IDS)
def test_only_integration_or_e2e_deselected_is_green_empty(
    tmp_path: Path, jobs: tuple[str, str]
) -> None:
    root = _project(tmp_path)
    (root / "tests" / "unit" / "test_a.py").unlink()
    res = _pytest(root, *jobs, "-m", "not integration and not e2e")
    assert res.returncode == 5, res.stdout + res.stderr


@pytest.mark.parametrize("jobs", JOBS, ids=JOB_IDS)
def test_the_normal_selection_runs(tmp_path: Path, jobs: tuple[str, str]) -> None:
    res = _pytest(_project(tmp_path), *jobs, "-m", "not integration and not e2e")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "1 passed" in res.stdout


@pytest.mark.parametrize("jobs", JOBS, ids=JOB_IDS)
def test_an_unmarked_test_in_a_marker_directory_stays_red(
    tmp_path: Path, jobs: tuple[str, str]
) -> None:
    root = _project(tmp_path)
    (root / "tests" / "e2e" / "test_c.py").write_text("def test_c() -> None:\n    pass\n")
    res = _pytest(root, *jobs, "-m", "not integration and not e2e")
    assert res.returncode not in (0, 5), res.stdout + res.stderr
    assert "must carry their marker" in res.stdout + res.stderr


# ── docs ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "rel",
    ["docs/python-profile.md", "skills/py-pytest/SKILL.md", "skills/py-init/assets/README.md"],
)
def test_the_docs_name_the_parallel_run_and_the_serial_escape(rel: str) -> None:
    text = (TOOLKIT / rel).read_text(encoding="utf-8")
    assert "pytest-xdist" in text
    assert "TEST_JOBS=0" in text
