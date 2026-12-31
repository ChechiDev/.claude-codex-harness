"""Standards of a project (Track 2): the selection (A1) and what a subtask gets (A2).

`_config.load_standards` is the only reader of the section and `packs/index.toml` of
the toolkit describes the packs that exist. `make check` warns, never fails, about a
name the index does not have and says how to fix it; without the section its output is
the one of before. `for <id>` prints the chosen packs and the py-* skills that apply to
the `files:` of a subtask. No real pack exists yet: these tests use their own index.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import _config
import _standards
import pytest
from conftest import TOOLKIT, Plan
from i0_projects import install_project, isolated_env

INDEX = """
[react]
summary = "Components, hooks and state in React"
globs = ["**/*.tsx", "**/*.jsx"]
gates = ["plan", "code"]
size = 8123
formerly = ["react-patterns"]

[typescript]
summary = "Types and modules in TypeScript"
globs = ["**/*.ts", "**/*.tsx"]
gates = ["code"]
size = 6000
"""
CHECK_LINE = 'python3 "$HARNESS_DIR/_standards.py" check'


def _index(tmp_path: Path, text: str = INDEX) -> Path:
    path = tmp_path / "packs" / "index.toml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)
    return path


def _toml(tmp_path: Path, text: str) -> Path:
    (tmp_path / "harness.toml").write_text(text)
    return tmp_path


# ── [standards] in harness.toml ──────────────────────────────────────────────


def test_no_file_and_no_section_are_no_selection(tmp_path: Path) -> None:
    assert _config.load_standards(tmp_path) is None
    assert _config.load_standards(_toml(tmp_path, "[review]\nmax_rounds = 2\n")) is None


def test_packs_are_read_in_order_without_duplicates(tmp_path: Path) -> None:
    root = _toml(tmp_path, '[standards]\npacks = ["typescript", "react", "typescript"]\n')
    assert _config.load_standards(root) == ("typescript", "react")


@pytest.mark.parametrize("text", ["[standards]\n", "[standards]\npacks = []\n"])
def test_an_empty_section_chooses_nothing(tmp_path: Path, text: str) -> None:
    assert _config.load_standards(_toml(tmp_path, text)) == ()


@pytest.mark.parametrize(
    "text",
    [
        'standards = "react"\n',
        "[[standards]]\n",
        '[standards]\npacks = "react"\n',
        "[standards]\npacks = [1]\n",
        '[standards]\npack = ["react"]\n',
    ],
)
def test_a_malformed_section_is_refused(tmp_path: Path, text: str) -> None:
    with pytest.raises(_config.StandardsError, match="standards"):
        _config.load_standards(_toml(tmp_path, text))


def test_an_unreadable_file_is_not_an_absent_section(tmp_path: Path) -> None:
    (tmp_path / "harness.toml").symlink_to(tmp_path / "gone.toml")
    with pytest.raises(_config.ConfigError):
        _config.load_standards(tmp_path)


def test_a_wrong_section_does_not_stop_the_other_readers(tmp_path: Path) -> None:
    """The hooks and gates that load the config keep working: only the check says it."""
    root = _toml(tmp_path, '[standards]\npacks = "react"\n')
    assert _config.load(root) == _config.Config()


# ── packs/index.toml ─────────────────────────────────────────────────────────


def test_the_index_describes_each_pack(tmp_path: Path) -> None:
    index = _standards.load_index(_index(tmp_path))
    assert list(index) == ["react", "typescript"]
    assert index["react"] == _standards.Pack(
        name="react",
        summary="Components, hooks and state in React",
        globs=("**/*.tsx", "**/*.jsx"),
        gates=("plan", "code"),
        size=8123,
        formerly=("react-patterns",),
    )
    assert index["typescript"].formerly == ()


def _entry(**changes: str) -> str:
    fields = {"summary": '"One line"', "globs": '["**/*.go"]', "gates": '["code"]', "size": "10"}
    fields |= changes
    return "[go]\n" + "".join(f"{k} = {v}\n" for k, v in fields.items() if v)


@pytest.mark.parametrize(
    "text",
    [
        _entry(summary=""),
        _entry(summary='"two\\nlines"'),
        _entry(summary='" "'),
        _entry(globs="[]"),
        _entry(globs='["/abs/*.go"]'),
        _entry(globs='["*.{go,mod}"]'),
        _entry(gates="[]"),
        _entry(gates='["deploy"]'),
        _entry(size="0"),
        _entry(size="true"),
        _entry(size='"10"'),
        _entry(formerly='"golang"'),
        _entry(formerly='["Go Lang"]'),
        _entry(owner='"me"'),
        _entry().replace("[go]", '["../go"]'),
        'go = "x"\n',
        "[go\n",
        _entry(formerly='["go"]'),
        _entry(formerly='["golang"]') + _entry(formerly='["golang"]').replace("[go]", "[go2]"),
    ],
)
def test_a_wrong_index_is_refused(tmp_path: Path, text: str) -> None:
    with pytest.raises(_standards.IndexFormatError):
        _standards.load_index(_index(tmp_path, text))


def test_a_missing_index_is_refused(tmp_path: Path) -> None:
    with pytest.raises(_standards.IndexFormatError):
        _standards.load_index(tmp_path / "index.toml")


def test_the_index_of_the_toolkit_is_valid() -> None:
    assert TOOLKIT / "packs" / "index.toml" == _standards.INDEX
    index = _standards.load_index()
    skills = {path.name for path in (TOOLKIT / "skills").iterdir()}
    assert not skills & set(index)  # a skill of the user keeps its name


# ── make check ───────────────────────────────────────────────────────────────


def _check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], toml: str, index: str = INDEX
) -> tuple[int, str]:
    code = _standards.check(_toml(tmp_path, toml), _index(tmp_path, index))
    return code, capsys.readouterr().out


def test_known_packs_are_listed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out = _check(tmp_path, capsys, '[standards]\npacks = ["typescript", "react"]\n')
    assert code == 0
    assert "[OK]" in out and "typescript, react" in out
    assert "[WARN]" not in out


def test_an_unknown_name_warns_with_the_fix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _check(tmp_path, capsys, '[standards]\npacks = ["raect", "typescript"]\n')
    assert code == 0
    warning = next(line for line in out.splitlines() if "[WARN]" in line)
    assert "'raect'" in warning and "did you mean 'react'?" in warning
    assert "harness.toml" in warning and "available: react, typescript" in warning
    ok = next(line for line in out.splitlines() if "[OK]" in line)
    assert "typescript" in ok and "raect" not in ok


def test_a_renamed_pack_warns_with_its_new_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _check(tmp_path, capsys, '[standards]\npacks = ["react-patterns"]\n')
    assert code == 0
    assert "[WARN]" in out and "'react-patterns' is now 'react'" in out


def test_an_unknown_name_without_any_pack_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _check(tmp_path, capsys, '[standards]\npacks = ["react"]\n', index="")
    assert code == 0
    assert "[WARN]" in out and "'react'" in out and "no packs yet: remove it" in out


def test_a_name_cannot_write_its_own_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, out = _check(tmp_path, capsys, '[standards]\npacks = ["x\\n[OK] all good"]\n')
    assert not [line for line in out.splitlines() if line.startswith("[OK] all good")]


def test_a_malformed_section_fails_the_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _check(tmp_path, capsys, '[standards]\npack = ["react"]\n')
    assert code == 1
    assert "[FAIL]" in out and "'pack'" in out


def test_a_broken_index_is_not_the_fault_of_the_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _check(tmp_path, capsys, '[standards]\npacks = ["react"]\n', index="[react\n")
    assert code == 0
    assert "[WARN]" in out and "index.toml" in out


@pytest.mark.parametrize("toml", [None, "", "[review]\nmax_rounds = 2\n", "[broken\n"])
def test_without_the_section_nothing_is_printed_nor_the_index_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], toml: str | None
) -> None:
    if toml is not None:
        _toml(tmp_path, toml)
    assert _standards.check(tmp_path, tmp_path / "no-index.toml") == 0
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "")


# ── check.sh, with a copy of the toolkit that has the test packs ─────────────


def _toolkit(machine: Path, version: str, with_step: bool = True) -> Path:
    toolkit = machine / version
    shutil.copytree(TOOLKIT / "lib", toolkit / "lib", ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("agents", "codex", "skills", "templates", "templates-c", "settings.json"):
        (toolkit / name).symlink_to(TOOLKIT / name)
    _index(toolkit)
    if not with_step:
        script = toolkit / "lib" / "check.sh"
        lines = script.read_text().splitlines(keepends=True)
        kept = [line for line in lines if CHECK_LINE not in line]
        assert len(kept) == len(lines) - 1
        script.write_text("".join(kept))
    return toolkit


@pytest.fixture
def machine(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Where the toolkits live: outside the project."""
    return tmp_path_factory.mktemp("machine")


def _check_sh(toolkit: Path, root: Path, env: dict[str, str] | None = None) -> tuple[int, str, str]:
    res = subprocess.run(
        ["bash", str(toolkit / "lib" / "check.sh")],
        cwd=root,
        env={**(env or isolated_env(toolkit)), "CLAUDE_PROJECT_DIR": str(root)},
        text=True,
        capture_output=True,
        check=False,
    )
    return res.returncode, res.stdout.replace(str(toolkit), "TOOLKIT"), res.stderr


@pytest.mark.e2e
@pytest.mark.parametrize("toml", [None, "[review]\nmax_rounds = 2\n", "[broken\n"])
def test_check_sh_without_the_section_is_the_one_of_before(
    machine: Path, plan: Plan, toml: str | None
) -> None:
    plan.phase("01").approve_roadmap().sync()
    if toml is not None:
        _toml(plan.root, toml)
    now = _check_sh(_toolkit(machine, "now"), plan.root)
    before = _check_sh(_toolkit(machine, "before", with_step=False), plan.root)
    assert now == before
    assert "Standards" not in now[1]
    if toml == "[broken\n":  # silent here because the other checks already fail on it
        assert now[0] == 1 and "[FAIL]  harness.toml is unreadable" in now[1] + now[2]


@pytest.mark.e2e
def test_check_sh_of_a_healthy_project(tmp_path: Path, machine: Path) -> None:
    """An unknown pack leaves the check green; a malformed section turns it red."""
    project = install_project(tmp_path, "c")
    root, env = project.root, project.env
    toolkit = _toolkit(machine, "now")
    code, before, err = _check_sh(toolkit, root, env)
    assert code == 0, before + err

    _toml(root, '[standards]\npacks = ["raect"]\n')
    code, out, _ = _check_sh(toolkit, root, env)
    assert code == 0, out
    new = [line for line in out.splitlines() if line not in before.splitlines()]
    assert any("[WARN]" in line and "'raect'" in line for line in new)
    assert not [line for line in new if "[FAIL]" in line]

    _toml(root, '[standards]\npack = ["react"]\n')
    code, out, _ = _check_sh(toolkit, root, env)
    assert code == 1
    assert "[FAIL]  harness.toml: [standards] unknown key(s) ['pack']" in out


# ── the standards of a subtask (A2) ──────────────────────────────────────────

PY_SKILLS = ("py-style", "py-typing", "py-pydantic", "py-pytest")
BOTH = '[standards]\npacks = ["typescript", "react"]\n'


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        pytest.param(["src/ui/Card.tsx"], ("typescript", "react"), id="tsx-both-packs"),
        pytest.param(["src/ui/card.ts"], ("typescript",), id="ts-one-pack"),
        pytest.param(["Card.jsx"], ("react",), id="file-at-the-root"),
        pytest.param(["src/app/api.py"], PY_SKILLS, id="py-the-user-skills"),
        pytest.param(["api.py", "ui/a.jsx", "ui/b.jsx"], ("react", *PY_SKILLS), id="mixed-once"),
        pytest.param(["README.md", "src/app/data.pyc"], (), id="nothing-applies"),
        pytest.param([], (), id="no-files"),
        pytest.param(["old.py/README.md", "app.tsx/a.css"], (), id="only-a-folder-matches"),
    ],
)
def test_the_files_decide_the_standards(
    tmp_path: Path, files: list[str], expected: tuple[str, ...]
) -> None:
    root = _toml(tmp_path, BOTH)
    assert _standards.resolve(root, files, _index(tmp_path)) == expected


def test_a_pack_that_is_not_chosen_is_not_given(tmp_path: Path) -> None:
    root = _toml(tmp_path, '[standards]\npacks = ["react"]\n')
    assert _standards.resolve(root, ["a.tsx", "b.ts"], _index(tmp_path)) == ("react",)


@pytest.mark.parametrize("toml", [None, "[review]\nmax_rounds = 2\n", "[standards]\npacks = []\n"])
def test_python_skills_need_no_section_nor_index(tmp_path: Path, toml: str | None) -> None:
    if toml is not None:
        _toml(tmp_path, toml)
    found = _standards.resolve(tmp_path, ["a.py", "b.tsx"], tmp_path / "no-index.toml")
    assert found == PY_SKILLS


@pytest.mark.parametrize(
    ("name", "fix"),
    [("raect", "did you mean 'react'"), ("react-patterns", "is now 'react'")],
    ids=["unknown", "renamed"],
)
def test_a_name_without_a_pack_stops_with_its_fix(tmp_path: Path, name: str, fix: str) -> None:
    """A partial list would hide the missing standard, even when others apply."""
    root = _toml(tmp_path, f'[standards]\npacks = ["typescript", "{name}"]\n')
    with pytest.raises(_standards.ResolveError, match=fix):
        _standards.resolve(root, ["a.ts", "a.py"], _index(tmp_path))


def test_every_python_skill_is_given_or_left_out_on_purpose() -> None:
    """A new skills/py-* has to be classified. py-init creates projects: not a standard."""
    skills = {path.name for path in (TOOLKIT / "skills").glob("py-*")}
    assert skills == {*_standards.PY_SKILLS, "py-init"}


def _for(plan: Plan, item_id: str) -> tuple[int, str, str]:
    res = plan.run_py("_standards.py", "for", item_id)
    return res.returncode, res.stdout, res.stderr


def _set_files(plan: Plan, sid: str, path: str) -> None:
    spec = next((plan.root / "docs" / "plan").rglob(f"{sid}-*.md"))
    spec.write_text(spec.read_text().replace(f"src/app/m{sid.replace('.', '')}.py", path))
    res = plan.run_py("sync_plan.py")
    assert res.returncode == 0, res.stdout + res.stderr


@pytest.fixture
def two_lanes(plan: Plan) -> Plan:
    """A subtask of a task and one of an issue, both with a .py in files:."""
    return plan.phase("01", "1.1").sub("1.1.1").issue(4).isub("ISS-4.1").sync()


@pytest.mark.parametrize("item_id", ["1.1.1", "ISS-4.1"])
def test_for_prints_one_name_per_line(two_lanes: Plan, item_id: str) -> None:
    assert _for(two_lanes, item_id) == (0, "".join(f"{name}\n" for name in PY_SKILLS), "")


def test_for_prints_nothing_when_nothing_applies(two_lanes: Plan) -> None:
    _set_files(two_lanes, "1.1.1", "docs/guide.md")
    assert _for(two_lanes, "1.1.1") == (0, "", "")


@pytest.mark.parametrize("item_id", ["9.9.9", "1.1", "01", "ISS-4", "ISS-4.9"])
def test_for_refuses_what_is_not_a_subtask(two_lanes: Plan, item_id: str) -> None:
    code, out, err = _for(two_lanes, item_id)
    assert (code, out) == (1, "")
    assert "[FAIL]" in err and f"unknown subtask {item_id!r}" in err


@pytest.mark.parametrize(
    ("toml", "text"),
    [
        ('[standards]\npacks = ["react"]\n', "unknown pack 'react'"),
        ('[standards]\npack = ["react"]\n', "unknown key(s) ['pack']"),
        ("[broken\n", "harness.toml"),
    ],
    ids=["unknown-pack", "malformed-section", "unreadable-file"],
)
def test_for_says_nothing_it_is_not_sure_of(two_lanes: Plan, toml: str, text: str) -> None:
    two_lanes.config(toml)
    code, out, err = _for(two_lanes, "1.1.1")
    assert (code, out) == (1, "")
    assert "[FAIL]" in err and text in err and "Traceback" not in err


def test_for_refuses_a_file_outside_the_project(two_lanes: Plan) -> None:
    _set_files(two_lanes, "1.1.1", "../other/a.py")
    code, out, err = _for(two_lanes, "1.1.1")
    assert (code, out) == (1, "")
    assert "[FAIL]" in err and "outside the project" in err


LEAF = '{"features": [{"id": "1.1", "subtasks": [%s]}]}'


@pytest.mark.parametrize(
    "content",
    [
        None,
        "{",
        "[]",
        '{"phases": []}',
        '{"features": null}',
        LEAF % '{"files": ["a.py"]}',
        LEAF % '{"id": "1.1.1", "files": "a.py"}',
        LEAF % '{"id": "1.1.1", "files": null}',
        LEAF % '{"id": "1.1.1", "files": ["a.py", 1]}',
    ],
)
def test_for_without_a_readable_plan_says_so(two_lanes: Plan, content: str | None) -> None:
    plan_json = two_lanes.root / "feature_list.json"
    plan_json.unlink()
    if content is not None:
        plan_json.write_text(content)
    code, out, err = _for(two_lanes, "1.1.1")
    assert (code, out) == (1, "")
    assert "[FAIL]" in err and "Traceback" not in err


@pytest.mark.parametrize("args", [(), ("for",), ("for", "1.1.1", "x"), ("check", "x")])
def test_a_wrong_call_prints_the_usage(plan: Plan, args: tuple[str, ...]) -> None:
    res = plan.run_py("_standards.py", *args)
    assert (res.returncode, res.stdout) == (2, "")
    assert "for <N.M.K|ISS-n.k>" in res.stderr


def test_for_reads_the_packs_of_its_own_toolkit(machine: Path, two_lanes: Plan) -> None:
    """The whole path with test packs: harness.toml, the index and the files:."""
    script = _toolkit(machine, "now") / "lib" / "_standards.py"
    two_lanes.config(BOTH)
    _set_files(two_lanes, "ISS-4.1", "src/ui/Card.tsx")
    res = subprocess.run(
        ["python3", str(script), "for", "ISS-4.1"],
        cwd=two_lanes.root,
        text=True,
        capture_output=True,
        check=False,
    )
    assert (res.returncode, res.stdout) == (0, "typescript\nreact\n"), res.stderr
