"""Checks of a project (Track 2, B1): the selection and which ones a subtask gets.

`_config.load_checks` is the only reader of `[checks]` and `codex/checks/index.toml` of the
toolkit describes the checks that exist. The base ones apply without being chosen, also
without the section; only harness.toml, which is the human's, takes one away (`off`) or
says that a point does not apply, with its reason. These tests use their own index; the
real checks have theirs (test_checks_base.py).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import _checks
import _config
import _standards
import pytest
from conftest import TOOLKIT, Plan
from i0_projects import install_project, isolated_env

INDEX = """
[lint]
summary = "Linter findings"
file = "static"
base = true
globs = ["**"]
gates = ["code"]
size = 900

[stability]
summary = "Errors, time limits and concurrency"
base = true
globs = ["**"]
gates = ["plan", "code", "security"]
size = 5000
formerly = ["resilience"]
[stability.points]
errors = "any project"
timeouts = "makes network calls: API, worker"

[component]
summary = "Components on their own"
base = true
globs = ["**/*.tsx"]
gates = ["code"]
size = 3000

[contract]
summary = "The API keeps its contract"
globs = ["src/api/**"]
gates = ["plan", "code"]
size = 4000
[contract.points]
schema = "API"

[fuzz]
summary = "Random input"
globs = ["**/*.py"]
gates = ["phase-close"]
size = 2000

[canary]
summary = "Part of the traffic first"
globs = ["**"]
gates = ["releases", "releases"]
size = 2000
"""
CHECK_LINE = 'python3 "$HARNESS_DIR/_checks.py" check'
NOT_APPLICABLE = '[checks.not_applicable]\n"stability.timeouts" = "no network calls"\n'


def _index(tmp_path: Path, text: str = INDEX) -> Path:
    path = tmp_path / "codex" / "checks" / "index.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _toml(tmp_path: Path, text: str) -> Path:
    (tmp_path / "harness.toml").write_text(text)
    return tmp_path


# ── [checks] in harness.toml ─────────────────────────────────────────────────


def test_no_file_and_no_section_are_no_selection(tmp_path: Path) -> None:
    assert _config.load_checks(tmp_path) is None
    assert _config.load_checks(_toml(tmp_path, "[review]\nmax_rounds = 2\n")) is None


def test_the_section_is_read_in_order_without_duplicates(tmp_path: Path) -> None:
    text = '[checks]\nuse = ["fuzz", "contract", "fuzz"]\noff = ["lint"]\n' + NOT_APPLICABLE
    assert _config.load_checks(_toml(tmp_path, text)) == _config.ChecksChoice(
        use=("fuzz", "contract"),
        off=("lint",),
        not_applicable={"stability.timeouts": "no network calls"},
    )


def test_an_empty_section_changes_nothing(tmp_path: Path) -> None:
    assert _config.load_checks(_toml(tmp_path, "[checks]\n")) == _config.ChecksChoice()


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ('checks = "fuzz"\n', "must be a table"),
        ("[[checks]]\n", "must be a table"),
        ('[checks]\nuse = "fuzz"\n', "use must be a list"),
        ("[checks]\noff = [1]\n", "off must be a list"),
        ('[checks]\nused = ["fuzz"]\n', "unknown key"),
        ('[checks]\nuse = ["lint"]\noff = ["lint"]\n', "both in use and in off: 'lint'"),
        ('[checks]\nnot_applicable = ["stability.timeouts"]\n', "not_applicable must be a table"),
        ('[checks.not_applicable]\nstability = "why"\n', "<check>.<point>"),
        ('[checks.not_applicable]\n"a.b.c" = "why"\n', "<check>.<point>"),
        ('[checks.not_applicable]\n"stability." = "why"\n', "<check>.<point>"),
        ('[checks.not_applicable]\nstability.timeouts = "why"\n', "in quotes"),
        ('[checks.not_applicable]\n"stability.timeouts" = ""\n', "reason"),
        ('[checks.not_applicable]\n"stability.timeouts" = " "\n', "reason"),
        ('[checks.not_applicable]\n"stability.timeouts" = true\n', "reason"),
        ('[checks.not_applicable]\n"stability.timeouts" = {why = "x"}\n', "say the reason"),
        ('[checks.not_applicable]\n"stability.timeouts" = "a\\n[OK] b"\n', "reason"),
    ],
)
def test_a_malformed_section_is_refused(tmp_path: Path, text: str, says: str) -> None:
    with pytest.raises(_config.ChecksError) as caught:
        _config.load_checks(_toml(tmp_path, text))
    assert says in str(caught.value) and "harness.toml: [checks" in str(caught.value)


def test_an_unreadable_file_is_not_an_absent_section(tmp_path: Path) -> None:
    (tmp_path / "harness.toml").symlink_to(tmp_path / "gone.toml")
    with pytest.raises(_config.ConfigError):
        _config.load_checks(tmp_path)


def test_a_wrong_section_does_not_stop_the_other_readers(tmp_path: Path) -> None:
    """The hooks and gates that load the config keep working: only the check says it."""
    root = _toml(tmp_path, '[checks]\nuse = "fuzz"\n')
    assert _config.load(root) == _config.Config()
    assert _config.load_standards(root) is None


# ── codex/checks/index.toml ──────────────────────────────────────────────────


def test_the_index_describes_each_check(tmp_path: Path) -> None:
    index = _checks.load_index(_index(tmp_path))
    assert list(index) == ["lint", "stability", "component", "contract", "fuzz", "canary"]
    assert index["stability"] == _checks.Check(
        name="stability",
        summary="Errors, time limits and concurrency",
        file="stability",
        base=True,
        globs=("**",),
        gates=("plan", "code", "security"),
        size=5000,
        points={"errors": "any project", "timeouts": "makes network calls: API, worker"},
        formerly=("resilience",),
    )
    assert index["lint"].file == "static"
    assert (index["fuzz"].base, index["fuzz"].points, index["fuzz"].formerly) == (False, {}, ())


def _entry(name: str = "load", **changes: str) -> str:
    fields = {"summary": '"One line"', "globs": '["**"]', "gates": '["code"]', "size": "10"}
    fields |= changes
    return f"[{name}]\n" + "".join(f"{k} = {v}\n" for k, v in fields.items() if v)


@pytest.mark.parametrize(
    "text",
    [
        _entry(summary=""),
        _entry(summary='"two\\nlines"'),
        _entry(globs="[]"),
        _entry(globs='["/abs/*.go"]'),
        _entry(gates="[]"),
        _entry(gates='["deploy"]'),
        _entry(size="true"),
        _entry(size="0"),
        _entry(base='"yes"'),
        _entry(file='"../reviewer"'),
        _entry(points='["timeouts"]'),
        _entry(points='{"Time Outs" = "API"}'),
        _entry(points='{timeouts = ""}'),
        _entry(formerly='["load"]'),
        _entry(formerly='"stress"'),
        _entry(owner='"me"'),
        _entry('"../load"'),
        'load = "x"\n',
        "[load\n",
        _entry(formerly='["stress"]') + _entry("soak", formerly='["stress"]'),
        _entry(file='"slow"') + _entry("soak", file='"slow"', size="11"),
    ],
)
def test_a_wrong_index_is_refused(tmp_path: Path, text: str) -> None:
    with pytest.raises(_standards.IndexFormatError, match="check|index.toml"):
        _checks.load_index(_index(tmp_path, text))


def test_a_missing_index_is_refused(tmp_path: Path) -> None:
    with pytest.raises(_standards.IndexFormatError):
        _checks.load_index(tmp_path / "index.toml")


def test_the_index_of_the_toolkit_is_valid() -> None:
    assert TOOLKIT / "codex" / "checks" / "index.toml" == _checks.INDEX
    for check in _checks.load_index().values():
        text = _checks.INDEX.parent / f"{check.file}.md"
        assert text.stat().st_size == check.size, check.name


# ── which ones a subtask gets ────────────────────────────────────────────────


def _resolve(tmp_path: Path, files: list[str], toml: str | None = None) -> list[str]:
    if toml is not None:
        _toml(tmp_path, toml)
    return [found.check.name for found in _checks.resolve(tmp_path, files, _index(tmp_path))]


@pytest.mark.parametrize("toml", [None, "[review]\nmax_rounds = 2\n", "[checks]\n"])
def test_the_base_applies_without_being_chosen(tmp_path: Path, toml: str | None) -> None:
    assert _resolve(tmp_path, ["src/api/cart.py"], toml) == ["lint", "stability"]


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        pytest.param(["src/api/cart.py"], ["lint", "stability", "fuzz", "contract"], id="both"),
        pytest.param(["src/cart.py"], ["lint", "stability", "fuzz"], id="one-chosen"),
        pytest.param(["ui/Cart.tsx"], ["lint", "stability", "component"], id="base-with-globs"),
        pytest.param([], ["lint", "stability"], id="tests-only-subtask"),
    ],
)
def test_the_files_decide_the_rest(tmp_path: Path, files: list[str], expected: list[str]) -> None:
    """The base first, in the order of the index; then the chosen ones, in theirs."""
    assert _resolve(tmp_path, files, '[checks]\nuse = ["fuzz", "contract"]\n') == expected


def test_a_base_check_listed_in_use_comes_once(tmp_path: Path) -> None:
    assert _resolve(tmp_path, ["a.md"], '[checks]\nuse = ["lint"]\n') == ["lint", "stability"]


def test_off_takes_a_base_check_away(tmp_path: Path) -> None:
    assert _resolve(tmp_path, ["a.py"], '[checks]\noff = ["lint"]\n') == ["stability"]


def test_what_only_runs_in_a_release_is_of_no_subtask(tmp_path: Path) -> None:
    assert "canary" not in _resolve(tmp_path, ["a.py"], '[checks]\nuse = ["canary"]\n')


def test_an_undecided_point_applies_and_the_other_keeps_its_reason(tmp_path: Path) -> None:
    root = _toml(tmp_path, NOT_APPLICABLE)
    found = {a.check.name: a for a in _checks.resolve(root, ["a.py"], _index(tmp_path))}
    assert found["stability"].points == ("errors",)
    assert found["stability"].not_applicable == {"timeouts": "no network calls"}
    assert (found["lint"].points, found["lint"].not_applicable) == ((), {})


@pytest.mark.parametrize(
    ("toml", "fix"),
    [
        ('[checks]\nuse = ["fuz"]\n', "did you mean 'fuzz'"),
        ('[checks]\noff = ["lnt"]\n', "did you mean 'lint'"),
        ('[checks]\noff = ["resilience"]\n', "is now 'stability'"),
        ('[checks.not_applicable]\n"stability.timeout" = "x"\n', "did you mean 'timeouts'"),
        ('[checks.not_applicable]\n"stabilty.timeouts" = "x"\n', "did you mean 'stability'"),
    ],
)
def test_an_unknown_name_stops_with_its_fix(tmp_path: Path, toml: str, fix: str) -> None:
    """A partial list would hide what is missing, or apply what the human took away."""
    with pytest.raises(_standards.ResolveError, match=fix):
        _resolve(tmp_path, ["a.py"], toml)


def test_a_broken_index_stops_even_without_the_section(tmp_path: Path) -> None:
    """The base comes from it: without the index nobody knows what has to be checked."""
    with pytest.raises(_standards.IndexFormatError):
        _checks.resolve(tmp_path, ["a.py"], tmp_path / "no-index.toml")


# ── make check ───────────────────────────────────────────────────────────────


def _check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], toml: str, index: str = INDEX
) -> tuple[int, str]:
    code = _checks.check(_toml(tmp_path, toml), _index(tmp_path, index))
    return code, capsys.readouterr().out


def _lines(out: str, label: str) -> list[str]:
    return [line for line in out.splitlines() if label in line]


def test_the_whole_selection_is_shown(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    toml = '[checks]\nuse = ["fuzz"]\noff = ["lint"]\n' + NOT_APPLICABLE
    code, out = _check(tmp_path, capsys, toml)
    assert code == 0 and not _lines(out, "[WARN]")
    (ok,) = _lines(out, "[OK]")
    assert "base: stability, component" in ok and "chosen: fuzz" in ok
    (off,) = _lines(out, "off:")
    assert "lint" in off
    (point,) = _lines(out, "not applicable:")
    assert "stability.timeouts (no network calls)" in point


@pytest.mark.parametrize(
    ("toml", "says"),
    [
        ('[checks]\nuse = ["fuz"]\n', ("use", "'fuz'", "did you mean 'fuzz'?", "available: ")),
        ('[checks]\noff = ["lnt"]\n', ("off", "'lnt'", "did you mean 'lint'?")),
        ('[checks]\nuse = ["resilience"]\n', ("use", "'resilience' is now 'stability'")),
        ('[checks]\noff = ["fuzz"]\n', ("off", "'fuzz' is not a base check")),
        (
            '[checks.not_applicable]\n"stability.timeout" = "x"\n',
            ("not_applicable", "'timeout'", "did you mean 'timeouts'?", "errors, timeouts"),
        ),
        (
            '[checks.not_applicable]\n"stability.Time_outs" = "x"\n',
            ("unknown point 'Time_outs'", "did you mean 'timeouts'?"),
        ),
        ('[checks.not_applicable]\n"Load Test.x" = "x"\n', ("unknown check 'Load Test'",)),
        ('[checks.not_applicable]\n"lint.x" = "x"\n', ("'x'", "has no points")),
        (
            '[checks.not_applicable]\n"resilience.timeouts" = "x"\n',
            ("'resilience' is now 'stability'",),
        ),
    ],
)
def test_a_name_that_does_not_exist_warns_with_the_fix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], toml: str, says: tuple[str, ...]
) -> None:
    code, out = _check(tmp_path, capsys, toml)
    assert code == 0
    (warning,) = _lines(out, "[WARN]")
    assert "harness.toml" in warning
    for text in says:
        assert text in warning


def test_an_unknown_name_without_any_check_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _check(tmp_path, capsys, '[checks]\nuse = ["fuzz"]\n', index="")
    assert code == 0
    assert "'fuzz'; the toolkit has no checks yet: remove it" in _lines(out, "[WARN]")[0]


def test_a_name_cannot_write_its_own_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, out = _check(tmp_path, capsys, '[checks]\nuse = ["x\\n[OK] all good"]\n')
    assert not [line for line in out.splitlines() if line.startswith("[OK] all good")]


def test_a_malformed_section_fails_the_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _check(tmp_path, capsys, '[checks]\nused = ["fuzz"]\n')
    assert code == 1
    assert "[FAIL]" in out and "'used'" in out


def test_a_broken_index_is_not_the_fault_of_the_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _check(tmp_path, capsys, '[checks]\nuse = ["fuzz"]\n', index="[fuzz\n")
    assert code == 0
    assert "index.toml" in _lines(out, "[WARN]")[0]


@pytest.mark.parametrize("toml", [None, "", "[review]\nmax_rounds = 2\n", "[broken\n"])
def test_without_the_section_nothing_is_printed_nor_the_index_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], toml: str | None
) -> None:
    if toml is not None:
        _toml(tmp_path, toml)
    assert _checks.check(tmp_path, tmp_path / "no-index.toml") == 0
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "")


# ── the command, and check.sh with a copy of the toolkit that has test checks ─


def _toolkit(machine: Path, version: str, with_step: bool = True) -> Path:
    toolkit = machine / version
    ignore = shutil.ignore_patterns("__pycache__")
    for name in ("lib", "codex"):
        shutil.copytree(TOOLKIT / name, toolkit / name, ignore=ignore)
    for name in ("agents", "packs", "skills", "templates", "templates-c", "settings.json"):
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


@pytest.fixture
def two_lanes(plan: Plan) -> Plan:
    """A subtask of a task and one of an issue, both with a .py in files:."""
    return plan.phase("01", "1.1").sub("1.1.1").issue(4).isub("ISS-4.1").sync()


@pytest.mark.parametrize("item_id", ["1.1.1", "ISS-4.1"])
def test_for_prints_each_check_and_its_points(machine: Path, two_lanes: Plan, item_id: str) -> None:
    script = _toolkit(machine, "now") / "lib" / "_checks.py"
    two_lanes.config('[checks]\nuse = ["fuzz"]\noff = ["lint"]\n' + NOT_APPLICABLE)
    res = subprocess.run(
        ["python3", str(script), "for", item_id],
        cwd=two_lanes.root,
        text=True,
        capture_output=True,
        check=False,
    )
    assert (res.returncode, res.stdout) == (0, "stability\nstability.errors\nfuzz\n"), res.stderr


def test_for_prints_nothing_while_the_toolkit_has_no_checks(two_lanes: Plan) -> None:
    if _checks.load_index():
        pytest.skip("the toolkit has checks")
    res = two_lanes.run_py("_checks.py", "for", "1.1.1")
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")


@pytest.mark.parametrize(
    ("toml", "item_id", "text"),
    [
        ("", "9.9.9", "unknown subtask '9.9.9'"),
        ('[checks]\nuse = ["nope"]\n', "1.1.1", "unknown check 'nope'"),
        ('[checks]\nused = ["fuzz"]\n', "1.1.1", "unknown key(s) ['used']"),
        ("[broken\n", "1.1.1", "harness.toml"),
    ],
)
def test_for_says_nothing_it_is_not_sure_of(
    two_lanes: Plan, toml: str, item_id: str, text: str
) -> None:
    two_lanes.config(toml)
    res = two_lanes.run_py("_checks.py", "for", item_id)
    assert (res.returncode, res.stdout) == (1, "")
    assert "[FAIL]" in res.stderr and text in res.stderr and "Traceback" not in res.stderr


@pytest.mark.parametrize("args", [(), ("for",), ("for", "1.1.1", "x"), ("check", "x")])
def test_a_wrong_call_prints_the_usage(plan: Plan, args: tuple[str, ...]) -> None:
    res = plan.run_py("_checks.py", *args)
    assert (res.returncode, res.stdout) == (2, "")
    assert "for <N.M.K|ISS-n.k>" in res.stderr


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
    assert "[checks]" not in now[1]


@pytest.mark.e2e
def test_check_sh_of_a_healthy_project(tmp_path: Path, machine: Path) -> None:
    """An unknown check leaves the check green; a malformed section turns it red."""
    project = install_project(tmp_path, "c")
    root, env = project.root, project.env
    toolkit = _toolkit(machine, "now")
    code, before, err = _check_sh(toolkit, root, env)
    assert code == 0, before + err

    _toml(root, '[checks]\nuse = ["fuz"]\n')
    code, out, _ = _check_sh(toolkit, root, env)
    assert code == 0, out
    new = [line for line in out.splitlines() if line not in before.splitlines()]
    assert any("[WARN]" in line and "'fuz'" in line for line in new)
    assert not [line for line in new if "[FAIL]" in line]

    _toml(root, '[checks]\nused = ["fuzz"]\n')
    code, out, _ = _check_sh(toolkit, root, env)
    assert code == 1
    assert "[FAIL]  harness.toml: [checks] unknown key(s) ['used']" in out
