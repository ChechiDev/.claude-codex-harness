"""A green check of an identical tree is reused, not run again (run_check.sh --reuse).

`run_check.sh --record` leaves the green record (.git/harness-check.ok, issue #55) and,
next to it, the environment and the output of that run (.git/harness-check.log).
`--reuse` hands that run on only when tree, check inputs and environment are exactly the
same; anything different, missing or in doubt runs the suite.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import _green_seal
import _guard
import pytest
from conftest import DECLARED, TOOLKIT, Project, bash_payload, write_payload

BLOCKED = 2
REUSED = "reused the green record"


@pytest.fixture
def runs(project: Project, tmp_path: Path) -> Callable[[], int]:
    """A committed project whose `make check` counts its runs outside the tree."""
    counter = tmp_path / "runs.txt"
    project.write("Makefile", f"check:\n\t@echo run >> {counter}\n\t@echo suite-output-marker\n")
    project.write(".gitignore", "harness\n.claude/\n.venv/\n.env\nuv.lock\n.python-version\n")
    project.commit_all("makefile")
    return lambda: len(counter.read_text().splitlines()) if counter.exists() else 0


def _check(
    project: Project, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return project.run("run_check.sh", None, "--record", *args, env=env)


def _reuse(
    project: Project, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return _check(project, "--reuse", *args, env=env)


def _out(res: subprocess.CompletedProcess[str]) -> str:
    return res.stdout + res.stderr


def _git_file(project: Project, name: str) -> Path:
    return project.root / ".git" / name


# ── the toolkit holds still while the suite runs ─────────────────────────────

MISSING_BYTECODE = """
import importlib.util, pathlib, sys
sources = pathlib.Path(sys.argv[1]).glob("*.py")
cached = {p.name: pathlib.Path(importlib.util.cache_from_source(str(p))) for p in sources}
print(*sorted(name for name, pyc in cached.items() if not pyc.is_file()))
"""


@pytest.mark.parametrize("path", [os.environ["PATH"], "/usr/bin:/bin"], ids=["suite", "system"])
def test_no_python_of_the_suite_has_bytecode_left_to_write_in_the_toolkit(path: str) -> None:
    """The fingerprint hashes the .pyc of another Python: one written between two readings,
    by a test running next to this one, is a change."""
    res = subprocess.run(
        ["python3", "-c", MISSING_BYTECODE, str(TOOLKIT / "lib")],
        env={"PATH": path},
        text=True,
        capture_output=True,
        check=True,
    )
    assert res.stdout.split() == []


# ── the same state is reused, and said ───────────────────────────────────────


def test_the_second_check_of_an_identical_tree_is_reused(
    project: Project, runs: Callable[[], int]
) -> None:
    first = _check(project)
    assert first.returncode == 0, _out(first)
    assert REUSED not in _out(first)
    second = _reuse(project)
    assert second.returncode == 0, _out(second)
    assert runs() == 1
    assert REUSED in second.stdout
    assert "HARNESS_FRESH_CHECK=1" in second.stdout  # how to force a run
    assert "suite-output-marker" in second.stdout  # the real output, not a claim


def test_the_log_of_a_reused_check_holds_the_output_of_the_run(
    project: Project, runs: Callable[[], int], tmp_path: Path
) -> None:
    _reuse(project, "--log", str(tmp_path / "first.log"))
    res = _reuse(project, "--log", str(tmp_path / "second.log"))
    log = (tmp_path / "second.log").read_text()
    assert runs() == 1, _out(res)
    assert REUSED in log
    assert "suite-output-marker" in log
    assert REUSED in res.stdout  # and on the terminal of the gate


def test_a_reused_check_can_be_reused_again(project: Project, runs: Callable[[], int]) -> None:
    for _ in range(3):
        assert _reuse(project).returncode == 0
    assert runs() == 1


# ── one byte of difference runs the suite ────────────────────────────────────


def _edit_tracked(project: Project) -> None:
    project.write(DECLARED, "x = 1\n")


def _add_untracked(project: Project) -> None:
    project.write("notes.txt", "n\n")


def _commit(project: Project) -> None:
    subprocess.run(
        ["git", "commit", "-q", "--allow-empty", "-m", "c"], cwd=project.root, check=True
    )


@pytest.mark.parametrize(
    "change",
    [
        _edit_tracked,
        _add_untracked,
        _commit,
        lambda p: p.write("uv.lock", "version = 1\n"),
        lambda p: p.write(".python-version", "3.13\n"),
        lambda p: p.write("harness.toml", "# x\n"),
        lambda p: p.write(".env", "A=1\n"),
    ],
    ids=["tracked", "untracked", "head", "uv.lock", "python-version", "harness.toml", "dotenv"],
)
def test_any_change_runs_the_suite(
    project: Project, runs: Callable[[], int], change: Callable[[Project], object]
) -> None:
    _check(project)
    change(project)
    res = _reuse(project)
    assert runs() == 2, _out(res)
    assert REUSED not in _out(res)


def _venv(project: Project, version: str = "3.12.1") -> Path:
    venv = project.root / ".venv"
    project.write(".venv/pyvenv.cfg", f"version_info = {version}\n")
    project.write(".venv/bin/python", "#!/bin/sh\n")
    project.write(".venv/lib/python3.12/site-packages/a-1.dist-info/RECORD", "a.py,,\n")
    return venv


@pytest.mark.parametrize(
    ("rel", "text"),
    [
        (".venv/pyvenv.cfg", "version_info = 3.13.0\n"),
        (".venv/bin/python", "#!/bin/sh\n# other\n"),
        (".venv/lib/python3.12/site-packages/b-2.dist-info/RECORD", "b.py,,\n"),
        (".venv/lib/python3.12/site-packages/a-1.dist-info/RECORD", "a.py,sha256=x,1\n"),
        (".venv/lib/python3.12/site-packages/x.pth", "/elsewhere\n"),
    ],
)
def test_another_interpreter_or_package_runs_the_suite(
    project: Project, runs: Callable[[], int], rel: str, text: str
) -> None:
    _venv(project)
    _check(project)
    _reuse(project)
    assert runs() == 1  # ignored files of the virtualenv alone do not prevent it
    project.write(rel, text)
    _reuse(project)
    assert runs() == 2


@pytest.mark.parametrize(
    "env",
    [
        {"DATABASE_URL": "postgres://other"},
        {"TZ": "Asia/Tokyo"},
        {"PATH": f"/tmp/other-tools:{os.environ['PATH']}"},
    ],
    ids=["variable", "allowlisted", "path"],
)
def test_another_environment_runs_the_suite(
    project: Project, runs: Callable[[], int], env: dict[str, str]
) -> None:
    _check(project)
    _reuse(project, env=env)
    assert runs() == 2


def test_claudes_shell_its_hooks_and_the_gates_share_the_run(
    project: Project, runs: Callable[[], int]
) -> None:
    _check(project)
    shell = {
        "CLAUDECODE": "1",
        "CLAUDE_CODE_ENTRYPOINT": "cli",
        "GIT_EDITOR": "true",
        "SHLVL": "7",
        "TERM": "dumb",
        "HARNESS_CODEX_MODE": "auto",
        "PATH": f"/home/u/.claude/rm-guard/abc:{os.environ['PATH']}",
    }
    res = _reuse(project, env=shell)
    assert runs() == 1, _out(res)


def test_the_mode_of_an_untracked_script_is_part_of_the_tree(
    project: Project, runs: Callable[[], int]
) -> None:
    script = project.write("tool.sh", "#!/bin/sh\n")
    script.chmod(0o755)
    _check(project)
    script.chmod(0o644)
    _reuse(project)
    assert runs() == 2


def test_the_target_of_an_untracked_link_is_part_of_the_tree(
    project: Project, runs: Callable[[], int]
) -> None:
    link = project.root / "data"
    link.symlink_to("missing-a")
    _check(project)
    link.unlink()
    link.symlink_to("missing-b")
    _reuse(project)
    assert runs() == 2


def test_line_endings_git_normalizes_are_part_of_the_tree(
    project: Project, runs: Callable[[], int]
) -> None:
    project.write(".gitattributes", "*.sh text eol=lf\n")
    script = project.write("tool.sh", "#!/bin/sh\necho x\n")
    project.commit_all("script")
    _check(project)
    script.write_bytes(b"#!/bin/sh\r\necho x\r\n")
    subprocess.run(["git", "add", "tool.sh"], cwd=project.root, check=True, capture_output=True)
    diff = subprocess.run(["git", "diff", "HEAD"], cwd=project.root, capture_output=True)
    assert diff.stdout == b""  # git sees no change
    _reuse(project)
    assert runs() == 2


def test_a_toolkit_script_that_cannot_run_any_more_moves_the_fingerprint(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lib = tmp_path / "lib"
    lib.mkdir()
    script = lib / "check.sh"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    (project.root / "harness").unlink()
    (project.root / "harness").symlink_to(lib)
    monkeypatch.setattr(_guard, "ROOT", project.root)
    monkeypatch.chdir(project.root)
    before = _guard.working_tree_fingerprint()
    script.chmod(0o644)
    assert before is not None
    assert _guard.working_tree_fingerprint() != before


def test_a_saved_output_that_cannot_be_delivered_runs_the_suite(
    project: Project, runs: Callable[[], int]
) -> None:
    _check(project)
    res = _reuse(project, "--log", "/dev/full")
    assert runs() == 2
    assert REUSED not in _out(res)


@pytest.mark.parametrize("tracked", [True, False], ids=["tracked", "untracked"])
def test_the_file_behind_a_link_is_part_of_the_tree(
    project: Project, runs: Callable[[], int], tmp_path: Path, tracked: bool
) -> None:
    shared = tmp_path / "shared.py"
    shared.write_text("x = 1\n")
    (project.root / "shared.py").symlink_to(shared)
    if tracked:
        project.commit_all("link")
    _check(project)
    _reuse(project)
    assert runs() == 1
    shared.write_text("x = 2\n")
    _reuse(project)
    assert runs() == 2


def test_a_link_to_a_directory_outside_prevents_the_reuse(
    project: Project, runs: Callable[[], int], tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (project.root / "data").symlink_to(outside)
    _check(project)
    _reuse(project)
    assert runs() == 2


def test_links_to_the_toolkit_and_inside_the_project_keep_the_reuse(
    project: Project, runs: Callable[[], int]
) -> None:
    (project.root / "tools").symlink_to(TOOLKIT / "skills")
    (project.root / "source").symlink_to("src")
    _check(project)
    _reuse(project)
    assert runs() == 1


EDITABLE = '{{"url": "file://{0}", "dir_info": {{"editable": true}}}}'


@pytest.mark.parametrize(
    "package", [("a-1.dist-info/direct_url.json", EDITABLE), ("_a.pth", "{0}")]
)
@pytest.mark.parametrize("inside", [True, False], ids=["inside", "outside"])
def test_an_editable_package_from_elsewhere_prevents_the_reuse(
    project: Project,
    runs: Callable[[], int],
    tmp_path: Path,
    package: tuple[str, str],
    inside: bool,
) -> None:
    _venv(project)
    source = project.root / "src" if inside else tmp_path / "sibling"
    source.mkdir(exist_ok=True)
    rel, text = package
    project.write(f".venv/lib/python3.12/site-packages/{rel}", text.format(source))
    _check(project)
    _reuse(project)
    assert runs() == (1 if inside else 2)


@pytest.mark.parametrize("name", ["tool.sh", DECLARED])
def test_losing_the_owners_execute_bit_is_a_change(
    project: Project, runs: Callable[[], int], name: str
) -> None:
    subprocess.run(["git", "config", "core.fileMode", "false"], cwd=project.root, check=True)
    path = project.write(name, "#!/bin/sh\n")
    path.chmod(0o755)
    _check(project)
    path.chmod(0o655)
    _reuse(project)
    assert runs() == 2


def _nested_repo(project: Project) -> Path:
    nested = project.root / "vendor"
    subprocess.run(["git", "init", "-q", str(nested)], check=True)
    return nested


def test_a_repository_inside_the_tree_prevents_the_reuse(
    project: Project, runs: Callable[[], int]
) -> None:
    """git names it, not its files: a change inside would not be seen."""
    (_nested_repo(project) / "a.py").write_text("x = 1\n")
    _check(project)
    _reuse(project)
    assert runs() == 2


def test_a_submodule_prevents_the_reuse(project: Project, runs: Callable[[], int]) -> None:
    """The gitlink stays the same when its checkout is gone (`submodule deinit`)."""
    nested = _nested_repo(project)
    git = ["git", "-c", "user.name=d", "-c", "user.email=d@e.x"]
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "c"], cwd=nested, check=True)
    subprocess.run(["git", "add", "vendor"], cwd=project.root, check=True, capture_output=True)
    project.commit_all("submodule")
    _check(project)
    _reuse(project)
    assert runs() == 2


def test_the_toolkit_files_behind_a_link_are_part_of_the_tree(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    skill = tmp_path / "toolkit" / "skills" / "a.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("one\n")
    (project.root / "tools").symlink_to(skill.parent)
    monkeypatch.setattr(_green_seal, "TOOLKIT", tmp_path / "toolkit")
    before = _green_seal.environment_digest(project.root)
    assert _green_seal.environment_digest(project.root) == before
    skill.write_text("two\n")
    assert _green_seal.environment_digest(project.root) != before


def test_a_link_to_a_directory_behind_a_toolkit_link_prevents_the_reuse(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    skills = tmp_path / "toolkit" / "skills"
    (skills / "sub").mkdir(parents=True)
    (project.root / "tools").symlink_to(skills)
    monkeypatch.setattr(_green_seal, "TOOLKIT", tmp_path / "toolkit")
    assert _green_seal.environment_digest(project.root)
    (skills / "sub" / "more").symlink_to(tmp_path)
    with pytest.raises(OSError, match="links to a directory"):
        _green_seal.environment_digest(project.root)


def test_an_unreadable_toolkit_directory_prevents_the_reuse(
    project: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed = tmp_path / "toolkit" / "skills" / "closed"
    closed.mkdir(parents=True)
    (project.root / "tools").symlink_to(closed.parent)
    monkeypatch.setattr(_green_seal, "TOOLKIT", tmp_path / "toolkit")
    closed.chmod(0)
    try:
        with pytest.raises(PermissionError):
            _green_seal.environment_digest(project.root)
    finally:
        closed.chmod(0o755)


@pytest.mark.parametrize("failing", ["diff", "ls-files", "rev-parse"])
def test_a_git_command_that_fails_gives_no_fingerprint(
    project: Project, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    real = _guard._git_out
    monkeypatch.setattr(_guard, "ROOT", project.root)
    assert _guard.working_tree_fingerprint() is not None
    monkeypatch.setattr(_guard, "_git_out", lambda *a: None if a[0] == failing else real(*a))
    assert _guard.working_tree_fingerprint() is None


# ── what never leaves a reusable run ─────────────────────────────────────────


def test_a_red_check_is_never_reused(project: Project, tmp_path: Path) -> None:
    counter = tmp_path / "red.txt"
    project.write("Makefile", f"check:\n\t@echo run >> {counter}\n\t@exit 1\n")
    for _ in range(2):
        assert _reuse(project).returncode != 0
    assert len(counter.read_text().splitlines()) == 2


def test_a_red_run_of_the_same_tree_voids_the_green_one(project: Project, tmp_path: Path) -> None:
    flag, counter = tmp_path / "red", tmp_path / "runs.txt"
    project.write("Makefile", f"check:\n\t@echo run >> {counter}\n\t@test ! -e {flag}\n")
    assert _check(project).returncode == 0
    flag.touch()  # an unstable test: same tree, now red
    assert _check(project).returncode != 0
    assert not _git_file(project, "harness-check.ok").exists()
    assert not _git_file(project, "harness-check.log").exists()
    assert _reuse(project).returncode != 0
    assert len(counter.read_text().splitlines()) == 3


def test_a_red_run_without_the_record_flag_voids_it_too(project: Project, tmp_path: Path) -> None:
    flag = tmp_path / "red"
    project.write("Makefile", f"check:\n\t@test ! -e {flag}\n")
    assert _check(project).returncode == 0
    flag.touch()
    assert project.run("run_check.sh").returncode != 0
    assert not _git_file(project, "harness-check.ok").exists()
    assert not _git_file(project, "harness-check.log").exists()


def test_a_tree_that_changes_during_the_run_is_not_reused(project: Project, tmp_path: Path) -> None:
    counter = tmp_path / "runs.txt"
    project.write("Makefile", f"check:\n\t@echo run >> {counter}\n\t@date +%N >> moved.txt\n")
    _check(project)
    _reuse(project)
    assert len(counter.read_text().splitlines()) == 2


def test_an_environment_that_changes_during_the_run_is_not_reused(
    project: Project, runs: Callable[[], int]
) -> None:
    text = (project.root / "Makefile").read_text()
    project.write("Makefile", text + "\t@date +%N >> .env\n")
    _check(project)
    _reuse(project)
    assert runs() == 2


def test_a_startup_hook_git_ignores_prevents_the_reuse(
    project: Project, runs: Callable[[], int]
) -> None:
    project.write(".git/info/exclude", "sitecustomize.py\n")
    project.write("sitecustomize.py", "x = 1\n")
    _check(project)
    _reuse(project)
    assert runs() == 2


def test_a_check_without_oracle_evidence_is_not_reused(
    project: Project, runs: Callable[[], int]
) -> None:
    project.write("progress/oracle_baseline.json", "{}\n")  # evidence: cannot establish
    project.write("progress/oracle_baseline.sha256", "x\n")
    res = _check(project)
    assert "[WARN]" in _out(res)
    _reuse(project)
    assert runs() == 2


# ── asking for a run ─────────────────────────────────────────────────────────


def test_the_human_can_force_a_run(project: Project, runs: Callable[[], int]) -> None:
    _check(project)
    res = _reuse(project, env={"HARNESS_FRESH_CHECK": "1"})
    assert runs() == 2
    assert REUSED not in _out(res)
    _reuse(project)  # and the forced run is as good as any
    assert runs() == 2


def test_without_the_flag_the_check_always_runs(project: Project, runs: Callable[[], int]) -> None:
    _check(project)
    _check(project)
    project.run("run_check.sh")
    assert runs() == 3


@pytest.mark.parametrize(
    ("args", "env"),
    [
        (("--assume", "roadmap"), {}),
        ((), {"HARNESS_CHECK_CMD": "echo override"}),
        ((), {"HARNESS_EXPECT_RED": "tests/x.py"}),
    ],
    ids=["assume", "override", "expect-red"],
)
def test_special_runs_never_reuse(
    project: Project, runs: Callable[[], int], args: tuple[str, ...], env: dict[str, str]
) -> None:
    _check(project)
    assert REUSED not in _out(_reuse(project, *args, env=env))


def test_hidden_index_flags_prevent_the_reuse(project: Project, runs: Callable[[], int]) -> None:
    _check(project)
    subprocess.run(
        ["git", "update-index", "--assume-unchanged", DECLARED], cwd=project.root, check=True
    )
    project.write(DECLARED, "hidden = 1\n")
    _reuse(project)
    assert runs() == 2


# ── a seal in doubt ──────────────────────────────────────────────────────────


def _drop(path: Path) -> None:
    path.unlink()


def _truncate(path: Path) -> None:
    path.write_bytes(path.read_bytes()[:-3])


def _forge(path: Path) -> None:
    path.write_bytes(path.read_bytes() + b"forged line\n")


def _newline(path: Path) -> None:
    path.write_bytes(path.read_bytes() + b"\n")


def _other_time(path: Path) -> None:
    head, _, body = path.read_bytes().partition(b"\n")
    path.write_bytes(head[:-4] + b"\xf1\n" + body)


def _garbage(path: Path) -> None:
    path.write_bytes(b"\xff\xfe\x00")


def _empty(path: Path) -> None:
    path.write_bytes(b"")


def _directory(path: Path) -> None:
    path.unlink()
    path.mkdir()


@pytest.mark.parametrize("name", ["harness-check.ok", "harness-check.log"])
@pytest.mark.parametrize(
    "damage", [_drop, _truncate, _forge, _newline, _other_time, _garbage, _empty, _directory]
)
def test_a_damaged_seal_runs_the_suite(
    project: Project, runs: Callable[[], int], name: str, damage: Callable[[Path], None]
) -> None:
    _check(project)
    damage(_git_file(project, name))
    res = _reuse(project)
    assert res.returncode == 0, _out(res)
    assert runs() == 2


# ── only the launcher writes it ──────────────────────────────────────────────


def _guard_bash(project: Project, command: str) -> int:
    return project.run("guard_bash.sh", bash_payload(command)).returncode


@pytest.mark.parametrize("name", ["harness-check.ok", "harness-check.log"])
def test_claude_cannot_write_the_seal(project: Project, name: str) -> None:
    target = f".git/{name}"
    write = project.run("guard_write.sh", write_payload(project.root / target))
    assert write.returncode == BLOCKED
    for command in (
        f"echo x > {target}",
        f"cp /tmp/x {target}",
        f"sed -i s/a/b/ {target}",
        f"python3 -c \"open('{target}', 'w').write('x')\"",
    ):
        assert _guard_bash(project, command) == BLOCKED, command


@pytest.mark.parametrize("name", ["harness-check.ok", "harness-check.log"])
def test_claude_cannot_write_the_seal_of_a_linked_worktree(
    project: Project, tmp_path: Path, name: str
) -> None:
    line = tmp_path / "line"
    subprocess.run(
        ["git", "worktree", "add", "-q", "-b", "line", str(line)], cwd=project.root, check=True
    )
    (line / "harness").symlink_to(TOOLKIT / "lib")
    linked = Project(line)
    target = project.root / ".git" / "worktrees" / "line" / name
    assert linked.run("guard_write.sh", write_payload(target)).returncode == BLOCKED
    assert _guard_bash(linked, f"echo x > {target}") == BLOCKED
    assert _guard_bash(linked, f'echo x > "$(git rev-parse --git-path {name})"') == BLOCKED


def test_claude_cannot_call_the_writer(project: Project) -> None:
    for command in (
        "python3 harness/_green_seal.py write a b /tmp/log",
        "python3 -m _green_seal write a b /tmp/log",
    ):
        assert _guard_bash(project, command) == BLOCKED, command
    assert _guard_bash(project, "python3 harness/_green_seal.py env") == 0


@pytest.mark.parametrize(
    "command",
    [
        "python3 -c \"import sys; sys.path.insert(0, 'harness'); import _green_seal; "
        "_green_seal.save(1, 'a', 'b', b'x')\"",
        "python3 -c \"from _green_seal import save; save(1, 'a', 'b', b'x')\"",
        "python3 <<'EOF'\nimport _green_seal\n_green_seal.save(1, 'a', 'b', b'x')\nEOF",
    ],
)
def test_claude_cannot_import_the_writer(project: Project, command: str) -> None:
    assert _guard_bash(project, command) == BLOCKED


def test_claude_cannot_record_with_its_own_tools_on_the_path(project: Project) -> None:
    for command in (
        "PATH=/tmp/fake:$PATH bash harness/run_check.sh --record",
        "export PATH=/tmp/fake:$PATH; ./harness/run_check.sh --record --reuse",
        "env PATH=/tmp/fake bash harness/run_check.sh --record",
    ):
        assert _guard_bash(project, command) == BLOCKED, command
    assert _guard_bash(project, "bash harness/run_check.sh --record") == 0
