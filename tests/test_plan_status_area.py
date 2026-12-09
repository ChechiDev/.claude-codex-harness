"""Area per task in `make status` (GitHub Project mirror, delivery 1).

harness.toml lists the project's Areas in order (`[[areas]]`: name + path globs).
A task's Area is the one that gathers most of its subtasks' `files:` (tests/ are
ignored; a tie goes to the first Area in the list; no match = Unassigned). Without
Areas nothing changes. `--by-area` groups the tree by Area, `--json` prints the plan
as data (phase / task / subtask, status, Area).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import _config
import plan_status
import pytest
from conftest import TOOLKIT, Plan

AREAS_TOML = """
[[areas]]
name = "Input"
paths = ["src/parser/**", "src/validator/**"]

[[areas]]
name = "Core"
paths = ["src/graph/**", "src/models/**"]

[[areas]]
name = "CLI"
paths = ["src/cli/**", "main.py"]
"""
DEFAULT_FILES = "- files:\n  - src/app/m{slug}.py\n"


def _areas(text: str = AREAS_TOML, tmp: Path | None = None) -> tuple[_config.Area, ...]:
    assert tmp is not None
    (tmp / "harness.toml").write_text(text)
    return _config.load_areas(tmp)


@pytest.fixture
def areas(tmp_path: Path) -> tuple[_config.Area, ...]:
    return _areas(tmp=tmp_path)


def _files(plan: Plan, sid: str, *files: str) -> None:
    """Replace the `files:` of a synced spec, then sync again."""
    n = f"{int(sid.split('.')[0]):02d}"
    spec = plan.root / "docs" / "plan" / f"phase-{n}-p{n}" / f"{sid}-s.md"
    block = "- files:\n" + "".join(f"  - {f}\n" for f in files)
    default = DEFAULT_FILES.format(slug=sid.replace(".", ""))
    spec.write_text(spec.read_text().replace(default, block))


def _project(plan: Plan, config: str | None = AREAS_TOML) -> Plan:
    """Phase 01: task 1.1 is Input (2 vs 1), 1.2 only tests, 1.3 Core."""
    plan.phase("01", "1.1", "1.2", "1.3").sub("1.1.1", "done").sub("1.1.2")
    plan.sub("1.2.1").sub("1.3.1").approve_roadmap().approve_phase("01").sync()
    _files(plan, "1.1.1", "src/parser/a.py", "src/graph/g.py", "tests/test_a.py")
    _files(plan, "1.1.2", "src/validator/v.py", "tests/test_v.py")
    _files(plan, "1.2.1", "tests/test_only.py", "docs/notes.md")
    _files(plan, "1.3.1", "src/models/m.py")
    if config is not None:
        plan.config(config)
    res = plan.run_py("sync_plan.py")
    assert res.returncode == 0, res.stdout + res.stderr
    return plan


# ── config ──────────────────────────────────────────────────────────────────


def test_areas_load_in_order(areas: tuple[_config.Area, ...]) -> None:
    assert [a.name for a in areas] == ["Input", "Core", "CLI"]
    assert areas[2].paths == ("src/cli/**", "main.py")


def test_no_file_or_no_areas_means_none(tmp_path: Path) -> None:
    assert _config.load_areas(tmp_path) == ()
    assert _areas('[git]\nbranch = "feat/{task}-{slug}"\n', tmp_path) == ()
    assert _config.load(tmp_path).areas == ()


def test_load_carries_the_areas(tmp_path: Path) -> None:
    _areas(tmp=tmp_path)
    assert [a.name for a in _config.load(tmp_path).areas] == ["Input", "Core", "CLI"]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('[areas]\nname = "X"\n', "[[areas]] must be an array of tables"),
        ("areas = []\n", "[[areas]] must list at least one area"),
        ('[[areas]]\npaths = ["src/**"]\n', "name must be"),
        ('[[areas]]\nname = ""\npaths = ["src/**"]\n', "name must be"),
        ('[[areas]]\nname = "A\\nB"\npaths = ["src/**"]\n', "name must be"),
        ('[[areas]]\nname = "A\\u2028B"\npaths = ["src/**"]\n', "name must be"),
        ('[[areas]]\nname = " A"\npaths = ["src/**"]\n', "name must be"),
        ('[[areas]]\nname = "A"\n', "paths must be a non-empty list"),
        ('[[areas]]\nname = "A"\npaths = []\n', "paths must be a non-empty list"),
        ('[[areas]]\nname = "A"\npaths = "src/**"\n', "paths must be a non-empty list"),
        ('[[areas]]\nname = "A"\npaths = ["src/[ab]/**"]\n', "paths must be a non-empty list"),
        ('[[areas]]\nname = "A"\npaths = ["/abs/**"]\n', "paths must be a non-empty list"),
        ('[[areas]]\nname = "A"\npaths = ["../up/**"]\n', "paths must be a non-empty list"),
        ('[[areas]]\nname = "A"\npaths = ["src/**"]\ncolor = "red"\n', "unknown key(s)"),
        (
            '[[areas]]\nname = "A"\npaths = ["a/**"]\n[[areas]]\nname = "a"\npaths = ["b/**"]\n',
            "duplicate area name",
        ),
        ('[[areas]]\nname = "Unassigned"\npaths = ["src/**"]\n', "is reserved"),
        ("[[areas]\n", "unreadable"),
    ],
)
def test_invalid_areas_fail_closed(tmp_path: Path, text: str, message: str) -> None:
    (tmp_path / "harness.toml").write_text(text)
    with pytest.raises(_config.ConfigError, match=re.escape(message)):
        _config.load_areas(tmp_path)
    with pytest.raises(_config.ConfigError):
        _config.load(tmp_path)


# ── the pure rule ───────────────────────────────────────────────────────────


def test_majority_wins(areas: tuple[_config.Area, ...]) -> None:
    files = ["src/graph/a.py", "src/parser/p.py", "src/graph/b.py"]
    assert plan_status.task_area(files, areas) == "Core"


def test_tie_goes_to_the_first_area_in_the_list(areas: tuple[_config.Area, ...]) -> None:
    assert plan_status.task_area(["src/cli/x.py", "src/graph/g.py"], areas) == "Core"
    assert plan_status.task_area(["src/graph/g.py", "src/parser/p.py"], areas) == "Input"


def test_tests_are_ignored(areas: tuple[_config.Area, ...]) -> None:
    files = ["tests/graph/t1.py", "tests/graph/t2.py", "src/parser/p.py"]
    assert plan_status.task_area(files, areas) == "Input"


def test_only_tests_docs_or_outside_is_unassigned(areas: tuple[_config.Area, ...]) -> None:
    files = ["tests/test_a.py", "docs/x.md", "README.md", "../src/parser/p.py"]
    assert plan_status.task_area(files, areas) == plan_status.UNASSIGNED == "Unassigned"
    assert plan_status.task_area([], areas) == "Unassigned"


def test_no_areas_means_no_area() -> None:
    assert plan_status.task_area(["src/parser/p.py"], ()) is None


def test_globs(tmp_path: Path) -> None:
    areas = _areas(
        '[[areas]]\nname = "Top"\npaths = ["src/*.py"]\n'
        '[[areas]]\nname = "Deep"\npaths = ["src/**/models/?.py"]\n'
        '[[areas]]\nname = "Entry"\npaths = ["main.py", "./src/cli"]\n',
        tmp_path,
    )
    assert plan_status.task_area(["src/a.py"], areas) == "Top"
    assert plan_status.task_area(["src/pkg/a.py"], areas) == "Unassigned"  # * = one segment
    assert plan_status.task_area(["src/x/y/models/m.py"], areas) == "Deep"
    assert plan_status.task_area(["src/models/m.py"], areas) == "Deep"  # **/ = zero or more
    assert plan_status.task_area(["src/models/mm.py"], areas) == "Unassigned"
    assert plan_status.task_area(["main.py"], areas) == "Entry"
    assert plan_status.task_area(["src/cli/run.py"], areas) == "Entry"  # a dir covers its files
    assert plan_status.task_area(["./src/./cli/run.py"], areas) == "Entry"


def test_a_file_counts_once_for_its_first_matching_area(tmp_path: Path) -> None:
    areas = _areas(
        '[[areas]]\nname = "A"\npaths = ["src/**"]\n[[areas]]\nname = "B"\npaths = ["src/b/**"]\n',
        tmp_path,
    )
    files = ["src/b/x.py", "src/b/x.py", "src/b/y.py"]  # repeated paths count once
    assert plan_status.task_area(files, areas) == "A"


def test_plan_areas_per_task_from_its_subtasks(plan: Plan) -> None:
    _project(plan)
    data = json.loads((plan.root / "feature_list.json").read_text())
    areas = _config.load_areas(plan.root)
    assert plan_status.plan_areas(data, areas) == {
        "1.1": "Input",
        "1.2": "Unassigned",
        "1.3": "Core",
    }
    assert plan_status.plan_areas(data, ()) == {}


# ── make status ─────────────────────────────────────────────────────────────


def _run(plan: Plan, *args: str) -> tuple[int, str, str]:
    res = plan.run_py("plan_status.py", *args)
    return res.returncode, res.stdout, res.stderr


def test_area_column_only_with_areas(plan: Plan) -> None:
    rc, out, err = _run(_project(plan))
    assert rc == 0, err
    assert "  1.1 Task 1.1 · in progress · area: Input" in out
    assert "  1.2 Task 1.2 · pending · area: Unassigned" in out
    assert "  1.3 Task 1.3 · pending · area: Core" in out


def test_without_areas_nothing_changes(plan: Plan) -> None:
    rc, out, err = _run(_project(plan, config=None))
    assert rc == 0, err
    assert "area:" not in out
    assert "  1.1 Task 1.1 · in progress\n" in out
    plan.config('[git]\nbranch = "feat/{task}-{slug}"\n')
    assert _run(plan)[1] == out


def test_by_area_groups_with_unassigned_last(plan: Plan) -> None:
    rc, out, err = _run(_project(plan), "--by-area")
    assert rc == 0, err
    lines = out.splitlines()
    heads = [ln for ln in lines if ln.startswith("Area ")]
    assert heads == ["Area Input · 1 task", "Area Core · 1 task", "Area Unassigned · 1 task"]
    start = lines.index("Area Input · 1 task")
    assert lines[start + 1].startswith("  Phase 01 — P01 · ")
    assert lines[start + 2] == "    1.1 Task 1.1 · in progress"
    assert lines[start + 3].endswith("1.1.1 Sub 1.1.1")
    assert lines[start + 3].startswith("      ")  # subtasks one level below their task
    assert "phase 01 ·" not in out  # the task line no longer repeats the phase
    assert "Next: " in out and "(3 subtasks)" not in out and "(4 subtasks)" in out


def _two_phases(plan: Plan) -> Plan:
    """Phase 01: 1.1 Input, 1.2 Core. Phase 02: 2.1 Input, 2.2 Unassigned (no Core)."""
    plan.phase("01", "1.1", "1.2").sub("1.1.1", "done").sub("1.2.1", "done")
    plan.phase("02", "2.1", "2.2").sub("2.1.1").sub("2.2.1")
    plan.approve_roadmap().approve_phase("01").approve_phase("02").sync()
    _files(plan, "1.1.1", "src/parser/a.py")
    _files(plan, "1.2.1", "src/graph/g.py")
    _files(plan, "2.1.1", "src/parser/b.py")
    _files(plan, "2.2.1", "docs/x.md")
    plan.config(AREAS_TOML)
    res = plan.run_py("sync_plan.py")
    assert res.returncode == 0, res.stdout + res.stderr
    return plan


def _group(out: str, head: str) -> list[str]:
    lines = out.splitlines()
    start = lines.index(head)
    end = next((i for i in range(start + 1, len(lines)) if not lines[i].startswith("  ")), None)
    return lines[start + 1 : end]


def test_by_area_phase_is_a_subtitle_with_title_and_state(plan: Plan) -> None:
    rc, out, err = _run(_two_phases(plan), "--by-area")
    assert rc == 0, err
    normal = {ln.split(" · ")[0]: ln for ln in _run(plan)[1].splitlines() if ln.startswith("Phase")}
    group = _group(out, "Area Input · 2 tasks")
    phases = [ln for ln in group if ln.startswith("  Phase")]
    assert [p.split(" · ")[0] for p in phases] == ["  Phase 01 — P01", "  Phase 02 — P02"]
    for ph in phases:  # same text and state as the normal view's phase header
        assert ph.strip() == normal[ph.split(" · ")[0].strip()]
    assert group.index("    1.1 Task 1.1 · done") < group.index(phases[1])
    assert "    2.1 Task 2.1 · pending" in group
    assert "      [TODO]  2.1.1 Sub 2.1.1" in group


def test_by_area_skips_phases_without_tasks_of_that_area(plan: Plan) -> None:
    rc, out, err = _run(_two_phases(plan), "--by-area")
    assert rc == 0, err
    core = _group(out, "Area Core · 1 task")
    assert [ln for ln in core if ln.startswith("  Phase")][0].startswith("  Phase 01 — P01")
    assert not any("Phase 02" in ln for ln in core)
    unassigned = _group(out, "Area Unassigned · 1 task")
    assert not any("Phase 01" in ln for ln in unassigned)
    assert any(ln.startswith("  Phase 02 — P02") for ln in unassigned)


def test_by_area_json_and_normal_view_untouched(plan: Plan) -> None:
    _two_phases(plan)
    normal = _run(plan)[1]
    assert "Phase 02 — P02" in normal and "  2.1 Task 2.1 · pending · area: Input" in normal
    data = json.loads(_run(plan, "--json")[1])
    assert {t["id"]: t["area"] for ph in data["phases"] for t in ph["tasks"]}["2.2"] == "Unassigned"


def test_by_area_without_areas_is_refused(plan: Plan) -> None:
    rc, out, err = _run(_project(plan, config=None), "--by-area")
    assert rc == 2
    assert out == ""
    assert "--by-area needs [[areas]] in harness.toml" in err


def test_json_is_the_plan_as_data(plan: Plan) -> None:
    rc, out, err = _run(_project(plan), "--json")
    assert rc == 0, err
    model = json.loads(out)
    assert model["schema"] == plan_status.JSON_SCHEMA
    assert model["areas"] == ["Input", "Core", "CLI"]
    (phase,) = model["phases"]
    assert (phase["id"], phase["title"], phase["done"], phase["total"]) == ("01", "P01", 1, 4)
    tasks = {t["id"]: t for t in phase["tasks"]}
    assert tasks["1.1"]["area"] == "Input"
    assert tasks["1.1"]["status"] == "in_progress"
    assert tasks["1.2"]["area"] == "Unassigned"
    sub = tasks["1.1"]["subtasks"][0]
    assert sub == {
        "id": "1.1.1",
        "title": "Sub 1.1.1",
        "status": "done",
        "files": ["src/parser/a.py", "src/graph/g.py", "tests/test_a.py"],
    }
    assert model["issues"] == []


def test_json_without_areas_has_null_area(plan: Plan) -> None:
    rc, out, err = _run(_project(plan, config=None), "--json")
    assert rc == 0, err
    model = json.loads(out)
    assert model["areas"] == []
    assert all(t["area"] is None for p in model["phases"] for t in p["tasks"])


def test_json_covers_issues(plan: Plan) -> None:
    plan.issue(7).isub("ISS-7.1").approve_issue(7)
    rc, out, err = _run(_project(plan), "--json")
    assert rc == 0, err
    (issue,) = json.loads(out)["issues"]
    assert issue["id"] == "ISS-7"
    assert issue["area"] == "Unassigned"  # src/app/... matches no Area
    assert [s["id"] for s in issue["subtasks"]] == ["ISS-7.1"]


def test_invalid_areas_fail_closed_in_status(plan: Plan) -> None:
    _project(plan, config='[[areas]]\nname = "A"\npaths = []\n')
    rc, out, err = _run(plan, "--json")
    assert (rc, out) == (1, "")
    assert "[FAIL] harness.toml: [[areas]]" in err
    rc, out, err = _run(plan, "--by-area")
    assert (rc, out) == (1, "")
    rc, out, err = _run(plan)  # the plain view still prints, without any Area
    assert rc == 0, err
    assert "area:" not in out
    assert "[FAIL] harness.toml: [[areas]]" in out


def test_a_config_path_that_is_not_a_file_fails_closed(plan: Plan) -> None:
    _project(plan, config=None)
    (plan.root / "harness.toml").symlink_to(plan.root / "missing.toml")
    with pytest.raises(_config.ConfigError, match="not a readable file"):
        _config.load_areas(plan.root)
    rc, out, err = _run(plan, "--json")
    assert (rc, out) == (1, "")
    assert "[FAIL] harness.toml" in err


def test_a_broken_file_without_areas_keeps_the_plain_view(plan: Plan) -> None:
    rc, before, err = _run(_project(plan, config=None))
    assert rc == 0, err
    plan.config('[git]\nbranch = "unterminated\n')
    rc, out, err = _run(plan)
    assert (rc, out) == (0, before)  # not an [[areas]] error: the plain view as before
    rc, out, err = _run(plan, "--json")
    assert (rc, out) == (1, "")
    assert "[FAIL] harness.toml is unreadable" in err


def test_parser_errors_fail_closed(plan: Plan) -> None:
    rc, before, err = _run(_project(plan, config=None))
    assert rc == 0, err
    plan.config(f"x = {'[' * 1200}{']' * 1200}\n")  # tomllib: RecursionError
    with pytest.raises(_config.ConfigError, match="unreadable"):
        _config.load(plan.root)
    plan.config(f"[review]\nmax_rounds = {'9' * 4301}\n")  # tomllib: a bare ValueError
    with pytest.raises(_config.ConfigError, match="unreadable"):
        _config.load(plan.root)
    assert _run(plan)[:2] == (0, before)
    rc, out, err = _run(plan, "--json")
    assert (rc, out) == (1, "")
    assert "[FAIL] harness.toml is unreadable" in err


@pytest.mark.skipif(os.geteuid() == 0, reason="root traverses any directory")
def test_an_untraversable_config_path_fails_closed(
    plan: Plan, request: pytest.FixtureRequest
) -> None:
    rc, before, err = _run(_project(plan, config=None))
    assert rc == 0, err
    locked = plan.root / "locked"
    locked.mkdir()
    (plan.root / "harness.toml").symlink_to(locked / "harness.toml")
    locked.chmod(0)
    request.addfinalizer(lambda: locked.chmod(0o700))  # tmp_path cleanup needs it
    with pytest.raises(_config.ConfigError, match="cannot be checked"):
        _config.load_areas(plan.root)
    assert _run(plan)[:2] == (0, before)
    rc, out, err = _run(plan, "--json")
    assert (rc, out) == (1, "")
    assert "[FAIL] harness.toml" in err


def test_unknown_flag_is_refused(plan: Plan) -> None:
    rc, out, _ = _run(_project(plan), "--bogus")
    assert rc == 2 and out == ""


def test_make_status_passes_the_flags(plan: Plan) -> None:
    _project(plan)
    (plan.root / "harness").symlink_to(TOOLKIT / "lib")
    shutil.copy(TOOLKIT / "templates" / "Makefile", plan.root / "Makefile")
    res = subprocess.run(
        ["make", "-s", "status", "STATUS_FLAGS=--json"],
        cwd=plan.root,
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert json.loads(res.stdout)["areas"] == ["Input", "Core", "CLI"]
