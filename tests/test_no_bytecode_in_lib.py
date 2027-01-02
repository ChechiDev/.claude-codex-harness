"""The toolkit neither writes nor reads bytecode in lib/.

The fingerprint of a tree hashes the toolkit, bytecode included. With a cache in lib/, a
second Python (or `-O`) importing a module for the first time moved the fingerprint of every
project of the machine, and a green check stopped counting. `lib/__pycache__` is a plain
file: Python can neither open nor create anything under it, whichever way it starts. The
one thing that moves the cache away, a prefix from the environment, each entry drops.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import _guard
import pytest
from conftest import TOOLKIT, Project

LIB = TOOLKIT / "lib"
CACHE = "__pycache__"
ENTRIES = sorted(
    path.name for path in LIB.glob("*.py") if '__name__ == "__main__"' in path.read_text("utf-8")
)
# What an installed project, the hooks or a person may start Python from.
SHIPPED = (
    *("lib", "templates", "templates-c", "agents", "codex", "compat", "global"),
    *("settings.json", "install.sh", "link-global.sh"),
)
RE_HARNESS_SCRIPT = re.compile(r"(?:harness|\$HARNESS_DIR|\$TOOLKIT/lib)/([A-Za-z_]\w*\.py)")
RE_OWN_CACHE = re.compile(
    r"PYTHONPYCACHEPREFIX|pycache_prefix(?! = None$)|compileall|py_compile", re.M
)
NO_PREFIX = ast.unparse(ast.parse('if __name__ == "__main__":\n    sys.pycache_prefix = None'))
RE_INLINE = re.compile(r"python3((?: -\w)*) -c '([^']*)'")
BROKEN = ("Traceback", "ImportError", "syntax error", "No such file", "command not found")
OPTIONS = [[], ["-O"], ["-OO"], ["-B"], ["-E", "-s"], ["-I"]]


@pytest.fixture
def toolkit(project: Project, tmp_path: Path) -> Path:
    """A private copy of lib/ as git would check it out, behind the link of the project."""
    lib = tmp_path / "toolkit" / "lib"
    keep_file = shutil.ignore_patterns("*.pyc")
    shutil.copytree(LIB, lib, symlinks=True, ignore=keep_file)
    if (lib / CACHE).is_dir():
        (lib / CACHE).rmdir()
    (project.root / "harness").unlink()
    (project.root / "harness").symlink_to(lib)
    return lib


def _tree(lib: Path) -> dict[str, str]:
    return {
        str(path.relative_to(lib)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in lib.rglob("*")
        if path.is_file()
    }


def _run(
    project: Project, *argv: str, stdin: str = "", prefix: Path | None = None
) -> subprocess.CompletedProcess[str]:
    """Run <argv> in the project; only <prefix>, if any, sends the bytecode elsewhere."""
    dropped = {"PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX", "PYTHONOPTIMIZE"}
    env = {name: value for name, value in os.environ.items() if name not in dropped}
    env |= {
        "CLAUDE_PROJECT_DIR": str(project.root),
        "CLAUDE_HOME": str(project.root / ".claude-home"),
        "HARNESS_GH": "/bin/false",
    }
    if prefix is not None:
        env["PYTHONPYCACHEPREFIX"] = str(prefix)
    return subprocess.run(
        argv, cwd=project.root, env=env, input=stdin, text=True, capture_output=True, check=False
    )


def _assert_it_ran(res: subprocess.CompletedProcess[str]) -> None:
    """It may refuse what it was asked, but it started and imported what it needs."""
    out = res.stdout + res.stderr
    assert 0 <= res.returncode < 126, out
    assert not [text for text in BROKEN if text in out], out


def _files(name: str) -> list[Path]:
    path = TOOLKIT / name
    found = [path] if path.is_file() else sorted(path.rglob("*"))
    return [item for item in found if item.is_file() and item.suffix != ".pyc"]


# ── the place of the cache ───────────────────────────────────────────────────


def test_every_directory_with_toolkit_modules_has_its_cache_blocked() -> None:
    folders = {path.parent for path in LIB.rglob("*.py")}
    assert folders == {LIB}
    for folder in folders:
        assert (folder / CACHE).is_file(), f"{folder / CACHE} must be a plain file"
        assert not (folder / CACHE).is_symlink()


def test_git_does_not_ignore_the_blocking_file() -> None:
    """The ignore rules are for cache directories. That it is committed shows in CI: its
    checkout only has the file if git tracks it, and the test above needs it."""
    res = subprocess.run(["git", "check-ignore", "-q", f"lib/{CACHE}"], cwd=TOOLKIT, check=False)
    assert res.returncode == 1


def test_a_pull_replaces_the_cache_directory_of_a_live_toolkit(tmp_path: Path) -> None:
    """The toolkit that is in use has a cache: the update takes its place, with no error."""

    def git(cwd: Path, *args: str) -> str:
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        argv = ["git", *who, *args]
        return subprocess.run(argv, cwd=cwd, check=True, capture_output=True, text=True).stdout

    origin, live = tmp_path / "origin", tmp_path / "live"
    (origin / "lib").mkdir(parents=True)
    (origin / "lib" / "mod.py").write_text("X = 1\n")
    shutil.copy(TOOLKIT / ".gitignore", origin / ".gitignore")
    git(origin, "init", "-q", "-b", "main")
    git(origin, "add", "-A")
    git(origin, "commit", "-qm", "before")
    git(tmp_path, "clone", "-q", str(origin), str(live))
    compile_all = [sys.executable, "-E", "-m", "compileall", "-q", str(live / "lib")]
    subprocess.run(compile_all, check=True)
    assert list((live / "lib" / CACHE).glob("*.pyc"))
    shutil.copy(LIB / CACHE, origin / "lib" / CACHE)
    git(origin, "add", "-A")
    git(origin, "commit", "-qm", "block the cache")
    git(live, "pull", "-q", "--ff-only")
    assert (live / "lib" / CACHE).is_file()
    assert git(live, "status", "--porcelain") == ""


# ── every way in ─────────────────────────────────────────────────────────────


def test_the_scripts_named_anywhere_are_the_entries_covered_here() -> None:
    named = {
        script
        for name in SHIPPED
        for path in _files(name)
        for script in RE_HARNESS_SCRIPT.findall(path.read_text("utf-8", errors="replace"))
        if (LIB / script).is_file()  # not the made-up names of a comment
    }
    assert named
    assert named <= set(ENTRIES)


def test_nothing_shipped_sends_the_bytecode_elsewhere() -> None:
    """A cache out of lib/ would be code that runs and that no fingerprint sees."""
    found = [
        str(path.relative_to(TOOLKIT))
        for name in SHIPPED
        for path in _files(name)
        if path != LIB / CACHE and RE_OWN_CACHE.search(path.read_text("utf-8", errors="replace"))
    ]
    assert found == []


@pytest.mark.parametrize("entry", ENTRIES)
def test_an_entry_drops_the_cache_prefix_before_it_imports_the_toolkit(entry: str) -> None:
    ours = {path.stem for path in LIB.glob("*.py")}
    for node in ast.parse((LIB / entry).read_text("utf-8")).body:
        if ast.unparse(node) == NO_PREFIX:
            return
        names = [alias.name for alias in getattr(node, "names", [])]
        assert not ours & {getattr(node, "module", None), *names}, ast.unparse(node)
    pytest.fail(f"{entry} never runs: {NO_PREFIX}")


def test_nothing_shipped_starts_a_toolkit_module_with_dash_m() -> None:
    """`-m` imports the module before it can drop the prefix: a script is run by its path."""
    ours = "|".join(sorted(path.stem for path in LIB.glob("*.py")))
    dash_m = re.compile(rf"python3?\b[^\n|;&]* -m (?:{ours})\b")
    found = [
        str(path.relative_to(TOOLKIT))
        for name in SHIPPED
        for path in _files(name)
        if dash_m.search(path.read_text("utf-8", errors="replace"))
    ]
    assert found == []


def test_inline_python_that_imports_the_toolkit_ignores_the_environment() -> None:
    """It is no entry that drops the prefix: `-I` does not read it."""
    inline = [
        (options, code)
        for path in LIB.glob("*.sh")
        for options, code in RE_INLINE.findall(path.read_text("utf-8"))
        if re.search(r"\bimport _[a-z]", code)
    ]
    assert inline
    assert all("-I" in options.split() for options, _ in inline)


@pytest.mark.parametrize("entry", ENTRIES)
def test_an_entry_leaves_no_bytecode(
    project: Project, toolkit: Path, tmp_path: Path, entry: str
) -> None:
    """Not in lib/, and not in the cache the environment names: nothing would hash it."""
    before = _tree(toolkit)
    elsewhere = tmp_path / "elsewhere"
    _assert_it_ran(_run(project, "python3", f"harness/{entry}", prefix=elsewhere))
    assert _tree(toolkit) == before
    assert list(elsewhere.rglob("*.pyc"))  # the standard library's, imported before
    for folder in (toolkit, project.root / "harness"):
        assert not (elsewhere / folder.relative_to("/")).exists()


@pytest.mark.parametrize("options", OPTIONS, ids=lambda options: " ".join(options) or "none")
def test_no_python_option_leaves_bytecode(
    project: Project, toolkit: Path, options: list[str]
) -> None:
    before = _tree(toolkit)
    code = "import sys; sys.path.insert(0, sys.argv[1]); import _guard, plan_status, project_sync"
    res = _run(project, "python3", *options, "-c", code, "harness")
    assert res.returncode == 0, res.stderr
    assert _tree(toolkit) == before


HOOK = json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls", "file_path": "a.txt"}})
SHELL_ENTRIES = [
    *("guard_bash.sh", "guard_read.sh", "guard_write.sh", "post_write.sh", "stop_gate.sh"),
    "workflow_sync.sh",
    *("gate.sh", "doc_gate.sh", "status.sh", "issue.sh", "session_launch.sh"),
    *("legacy_inventory.sh", "review_with_codex.sh"),
]
NO_PYTHON = {"_clean_env.sh", "_colors.sh", "scaffold_c.sh", "scaffold_python.sh"}
MORE_COMMANDS = [
    ["bash", "harness/check.sh"],
    ["bash", "harness/run_check.sh", "--record"],
    ["make", "status"],
    ["make", "plan"],
]


def test_every_shell_script_is_covered() -> None:
    ran_below = {Path(argv[1]).name for argv in MORE_COMMANDS if argv[0] == "bash"}
    scripts = {path.name for path in LIB.glob("*.sh")}
    assert scripts == {*SHELL_ENTRIES, *NO_PYTHON, *ran_below}
    for name in NO_PYTHON:
        assert not re.search(r"^[^#]*\bpython3 ", (LIB / name).read_text("utf-8"), re.M)


@pytest.mark.parametrize("script", SHELL_ENTRIES)
def test_a_shell_entry_or_hook_leaves_no_bytecode(
    project: Project, toolkit: Path, script: str
) -> None:
    before = _tree(toolkit)
    _assert_it_ran(_run(project, "bash", f"harness/{script}", stdin=HOOK))
    assert _tree(toolkit) == before


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(argv, marks=[pytest.mark.e2e] if "run_check.sh" in argv[1] else [])
        for argv in MORE_COMMANDS
    ],
    ids=" ".join,
)
def test_a_check_or_a_make_target_leaves_no_bytecode(
    project: Project, toolkit: Path, argv: list[str]
) -> None:
    project.write("Makefile", "verify:\n\t@true\ninclude harness/harness.mk\n")
    before = _tree(toolkit)
    _assert_it_ran(_run(project, *argv))
    assert _tree(toolkit) == before


# ── the fingerprint ──────────────────────────────────────────────────────────


def _fingerprint(project: Project) -> str:
    res = _run(project, "python3", "-E", "-s", "harness/_guard.py", "fingerprint")
    assert res.returncode == 0 and res.stdout.strip(), res.stderr
    return res.stdout.strip()


@pytest.mark.parametrize("other", [["python3", "-O"], ["/usr/bin/python3"]], ids=["-O", "system"])
def test_another_interpreter_does_not_move_the_fingerprint(
    project: Project, toolkit: Path, other: list[str]
) -> None:
    """`-O` caches under another name, like a Python of another version: the system's is one
    in CI."""
    before = _fingerprint(project)
    res = _run(project, *other, "harness/_harness.py", "done-ids")
    assert "Traceback" not in res.stderr
    assert _fingerprint(project) == before


def _digest(root: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(_guard, "ROOT", root)
    digest = hashlib.sha256()
    assert _guard._paths_part(digest, "toolkit", ("harness",))
    return digest.hexdigest()


@pytest.mark.parametrize("planted", [False, True])
def test_putting_the_cache_back_moves_the_fingerprint(
    project: Project, toolkit: Path, monkeypatch: pytest.MonkeyPatch, planted: bool
) -> None:
    """Without the file Python would read a .pyc again: that is a change of the toolkit."""
    before = _digest(project.root, monkeypatch)
    (toolkit / CACHE).unlink()
    if planted:
        (toolkit / CACHE).mkdir()
        (toolkit / CACHE / f"_harness.{sys.implementation.cache_tag}.pyc").write_bytes(b"x")
    assert _digest(project.root, monkeypatch) != before
