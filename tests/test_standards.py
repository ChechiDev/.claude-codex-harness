"""Standards selection (Track 2, A1): `[standards] packs` of harness.toml.

`_config.load_standards` is the only reader of the section and `packs/index.toml` of
the toolkit describes the packs that exist. `make check` warns, never fails, about a
name the index does not have and says how to fix it; without the section its output is
the one of before. No real pack exists yet: these tests use their own index.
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
