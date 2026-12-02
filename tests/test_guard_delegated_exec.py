"""Bash guard: delegated execution and indirect sealing calls are blocked (fail closed).

Delegated execution: a terminal multiplexer / pane manager or an agent CLI runs its
work in another terminal or session, where the guard and the project hooks never see
it. Indirect sealing: a human-only or harness-only sealing operation reached through
a form the guard used to miss (python -c, runpy, globs, substitutions, xargs, project
scripts and copies). Every command here is only passed to the guard, never run.
"""

from __future__ import annotations

import pytest
from _guard import MSG_DELEGATED, MSG_SEAL
from conftest import TOOLKIT, Project, bash_payload

BLOCKED = 2
SEAL = "./harness/review_with_codex.sh seal 1.1.1"


def _guard(project: Project, command: str) -> int:
    res = project.run("guard_bash.sh", bash_payload(command))
    assert res.returncode in (0, BLOCKED), res.stdout + res.stderr
    return res.returncode


# ── delegated execution ─────────────────────────────────────────────────────

DELEGATED = [
    'herdr pane send-text w9:p1 "git commit -m x" && herdr pane send-keys w9:p1 Enter',
    'herdr pane run w9:p1 "git commit -m x"',
    'herdr agent prompt w9:p1 "./harness/review_with_codex.sh seal 1.1.1"',
    "herdr pane list",
    "env herdr pane run w9:p1 ls",
    "bash -c 'herdr pane run w9:p1 ls'",
    "/usr/local/bin/herdr pane run w9:p1 ls",
    'tmux send-keys -t 0 "git commit -m x" Enter',
    "tmux new-session -d",
    'screen -S s -X stuff "git commit -m x"',
    'zellij action write-chars "git commit -m x"',
    "byobu new-session -d",
    "dtach -n /tmp/s sh",
    "abduco -n s sh",
    'kitty @ send-text "git commit -m x"',
    'wezterm cli send-text "git commit -m x"',
    'claude --bare -p "commit"',
    'claude --setting-sources user -p "commit"',
    'claude --dangerously-skip-permissions -p "commit"',
    'claude -p "commit"',
    "claude",
    'codex exec "commit"',
    "codex",
    # wrappers and runners
    "exec tmux new-session -d",
    'nohup codex exec "commit" &',
    'setsid -f claude -p "commit"',
    "timeout 5 herdr pane list",
    'sudo -u me claude -p "commit"',
    'watch -n 1 "herdr pane run w9:p1 ls"',
    "ssh localhost tmux send-keys x",
    "echo x | xargs tmux send-keys -t 0",
    "find . -name x -exec tmux send-keys -t 0 {} ;",
    'sh -c "nohup tmux new-session -d"',
    'eval "tmux new-session -d"',
    'echo "$(claude -p commit)"',
    '$(which claude) -p "commit"',
    "`which codex` exec x",
    # inline code of an interpreter
    "python3 -c \"import subprocess; subprocess.run(['herdr', 'pane', 'run', 'w9:p1', 'ls'])\"",
    "python3 - <<'EOF'\nimport os\nos.system('tmux send-keys x')\nEOF",
    "perl -e 'system(\"tmux send-keys x\")'",
    "node -e \"require('child_process').execSync('claude -p x')\"",
]


@pytest.mark.parametrize("command", DELEGATED)
def test_delegated_execution_is_blocked(project: Project, command: str) -> None:
    assert _guard(project, command) == BLOCKED


@pytest.mark.parametrize("runner", ["bash tools/dev.sh", "./tools/dev.sh", "sh tools/dev.sh"])
def test_a_project_script_that_starts_a_multiplexer_is_blocked(
    project: Project, runner: str
) -> None:
    script = project.write("tools/dev.sh", "#!/bin/sh\nruff check .\ntmux new-session -d\n")
    script.chmod(0o755)
    assert _guard(project, runner) == BLOCKED


# ── indirect sealing calls ──────────────────────────────────────────────────

INDIRECT = [
    "python3 -c \"import sys; sys.path.insert(0, 'harness'); import _guard; _guard.seal('1.1.1')\"",
    "python3 -c \"import sys; sys.path.insert(0, 'harness'); import _legacy; _legacy.main()\" seal",
    "python3 -c \"import runpy, sys; sys.argv = ['x', 'seal']; "
    "runpy.run_path('harness/_legacy.py', run_name='__main__')\"",
    'cd harness && python3 -c "import _legacy; _legacy.main()" seal',
    'PYTHONPATH=harness python3 -c "from _verdict import main; main()" commit',
    "python3 -m runpy harness/_legacy.py seal",
    "python3 - <<'EOF'\nimport sys\nsys.path.insert(0, 'harness')\nimport _guard\nEOF",
    "cd harness && python3 -c 'import sys, _guard; _guard.main(sys.argv[1:])' seal 1.1.1",
    "cd harness && python3 -c \"import importlib; importlib.import_module('_legacy').main()\" seal",
    # globs, substitutions, xargs, stdin, find
    "python3 harness/_changelog*.py consolidate --apply",
    "python3 harness/_change?og.py consolidate --apply",
    "python3 harness/_changelog.py consolidate $(echo --apply)",
    "python3 $(echo harness/_changelog.py) consolidate --apply",
    "echo --apply | xargs python3 harness/_changelog.py consolidate",
    "python3 - consolidate --apply < harness/_changelog.py",
    "find harness -name _legacy.py -exec python3 {} seal ;",
    "bash harness/review_with_codex*.sh seal 1.1.1",
    "./harness/review_with_codex.sh $(echo seal) 1.1.1",
    "echo seal | xargs ./harness/review_with_codex.sh",
    "ls harness/_legacy.py | xargs -I{} python3 {} seal",
]


@pytest.mark.parametrize("command", INDIRECT)
def test_indirect_sealer_is_blocked(project: Project, command: str) -> None:
    assert _guard(project, command) == BLOCKED


# One indirect form per sealer: the module imported by inline Python code, and the
# script named through a glob.
PY_SEALERS = [
    ("_guard", "seal"),
    ("_legacy", "seal"),
    ("_verdict", "commit"),
    ("_gate_run", "record"),
    ("_oracle", "contract-approve"),
    ("_contract", "baseline-seal"),
    ("_resume", "begin"),
    ("_changelog", "activate"),
    ("_releases", "seal"),
]


@pytest.mark.parametrize(("module", "sub"), PY_SEALERS)
def test_each_sealer_module_imported_by_inline_code_is_blocked(
    project: Project, module: str, sub: str
) -> None:
    code = f"import sys; sys.path.insert(0, 'harness'); import {module}; {module}.main()"
    assert _guard(project, f'python3 -c "{code}" {sub}') == BLOCKED


@pytest.mark.parametrize(("module", "sub"), PY_SEALERS)
def test_each_sealer_named_through_a_glob_is_blocked(
    project: Project, module: str, sub: str
) -> None:
    assert _guard(project, f"python3 harness/{module[:-1]}?.py {sub} 1.1.1") == BLOCKED


@pytest.mark.parametrize(
    "command",
    [
        "bash harness/legacy_inv*.sh seal",
        "bash harness/review_with_cod?x.sh seal 1.1.1",
        f"bash {TOOLKIT}/instal?.sh . --changelog --apply",
    ],
)
def test_each_shell_sealer_named_through_a_glob_is_blocked(project: Project, command: str) -> None:
    assert _guard(project, command) == BLOCKED


def test_a_project_shell_script_that_seals_is_blocked(project: Project) -> None:
    project.write("tools/s.sh", "#!/bin/sh\nruff check .\n" + SEAL + "\n")
    assert _guard(project, "bash tools/s.sh") == BLOCKED


def test_a_project_python_script_that_imports_a_sealer_is_blocked(project: Project) -> None:
    code = "import sys\nsys.path.insert(0, 'harness')\nimport _guard\n_guard.seal('1.1.1')\n"
    project.write("tools/r.py", code)
    assert _guard(project, "python3 tools/r.py") == BLOCKED


def test_a_copy_of_a_sealer_run_from_the_project_is_blocked(project: Project) -> None:
    project.write("x.py", (TOOLKIT / "lib" / "_changelog.py").read_text())
    assert _guard(project, "python3 x.py consolidate --apply") == BLOCKED


# ── controls: still blocked directly, and no false positives ────────────────


@pytest.mark.parametrize("command", ["git commit -m x", SEAL])
def test_direct_form_stays_blocked(project: Project, command: str) -> None:
    assert _guard(project, command) == BLOCKED


ALLOWED = [
    # reading or mentioning the names
    "grep -rn herdr docs",
    "cat docs/tmux.md",
    "ls .claude/codex",
    "which claude",
    "command -v codex",
    "command -v harness/_guard.py",
    "type tmux",
    'echo "run tmux later"',
    "git log --grep=claude",
    "ps aux | grep -i claude",
    "pgrep -f herdr",
    "claude --version",
    "codex --version",
    "herdr --help",
    "python3 -c \"import json; print(json.dumps({'tool': 'x'}))\"",
    # inline code that only reads a sealer's file or a data file, or prints a name
    "python3 -c \"print(open('harness/_guard.py').read())\"",
    "perl -e 'open(F, \"<progress/legacy_inventory.json\"); print <F>'",
    "python3 -c \"print('use tmux for that')\"",
    # the leader / implementer / claude-planner routine on a project with work in progress
    "make status",
    "make check",
    "make env-check",
    "uv run pytest -q",
    "uv run ruff check .",
    "uv run mypy src",
    "git status",
    "git diff --stat",
    "git log --oneline -5",
    "gh pr view 3",
    "./harness/review_with_codex.sh plan 1.1.1",
    "./harness/review_with_codex.sh code 1.1.1",
    "./harness/review_with_codex.sh close 1.1.1",
    'for id in 1.1.1 1.1.2; do ./harness/review_with_codex.sh plan "$id"; done',
    "echo 1.1.1 | xargs ./harness/review_with_codex.sh plan",
    "./harness/session_launch.sh 1.1.1 --worktree ../wt-1.1.1",
    "./harness/session_launch.sh 1.1.1 --worktree ../wt-1.1.1 --exec",
    "python3 harness/_changelog.py due 1.1.1",
    "python3 harness/_changelog.py fragment 1.1.1",
    "python3 harness/_changelog.py consolidate",
    "cat harness/_guard.py",
    "grep -n seal harness/_legacy.py",
]


@pytest.mark.parametrize("command", ALLOWED)
def test_routine_commands_are_allowed(project: Project, command: str) -> None:
    assert _guard(project, command) == 0


def test_a_project_python_script_with_a_lookalike_module_is_allowed(project: Project) -> None:
    project.write("tools/report.py", "from app._contract import load\nprint(load())\n")
    assert _guard(project, "python3 tools/report.py") == 0


def test_a_project_script_without_delegation_is_allowed(project: Project) -> None:
    project.write("tools/lint.sh", "#!/bin/sh\n# runs in tmux too\nruff check .\n")
    assert _guard(project, "bash tools/lint.sh") == 0


# ── review of #142: each case checks the reason, not only the exit code ─────

SEALED = MSG_SEAL
DELEGATED_MSG = MSG_DELEGATED.partition("{cmd}'")[2]  # the text after the command name


def _reason(project: Project, command: str) -> str:
    """The guard's refusal text; the call must be blocked."""
    res = project.run("guard_bash.sh", bash_payload(command))
    assert res.returncode == BLOCKED, res.stdout + res.stderr
    return res.stderr


def _link(project: Project, rel: str, target: str) -> None:
    (project.root / rel).symlink_to(TOOLKIT / "lib" / target)


# M1: a symbolic link to a sealer is judged by the script it points to.
@pytest.mark.parametrize(
    ("target", "command"),
    [
        ("_changelog.py", "python3 lnk.py consolidate --apply"),
        ("_guard.py", "python3 lnk.py seal 1.1.1"),
        ("_legacy.py", "python3 lnk.py seal"),
        ("review_with_codex.sh", "bash lnk.py seal 1.1.1"),
        ("review_with_codex.sh", "./lnk.py seal 1.1.1"),
        ("review_with_codex.sh", "../lnk.py seal 1.1.1"),
    ],
)
def test_a_link_to_a_sealer_is_blocked(project: Project, target: str, command: str) -> None:
    _link(project, "lnk.py", target)
    if command.startswith("../"):  # run from a subdirectory: the path is not the name
        (project.root / "tools").mkdir()
        command = f"cd tools && {command}"
    assert SEALED in _reason(project, command)


def test_a_link_to_a_sealer_still_runs_a_read_only_subcommand(project: Project) -> None:
    _link(project, "lnk.py", "_changelog.py")
    assert _guard(project, "python3 lnk.py due 1.1.1") == 0


# M2: the sealer's location may come from the command line instead of the file.
@pytest.mark.parametrize(
    "command",
    [
        "PYTHONPATH=harness python3 tools/imp.py consolidate --apply",
        'cd harness && python3 "$CLAUDE_PROJECT_DIR/tools/imp.py" consolidate --apply',
    ],
)
def test_a_project_script_importing_a_sealer_found_through_the_line_is_blocked(
    project: Project, command: str
) -> None:
    project.write("tools/imp.py", "import _changelog\n_changelog.main()\n")
    assert SEALED in _reason(project, command)


def test_a_project_script_without_a_sealer_import_is_allowed_with_harness_on_the_path(
    project: Project,
) -> None:
    project.write("tools/ok.py", "import json\nprint(json.dumps({}))\n")
    assert _guard(project, "PYTHONPATH=harness python3 tools/ok.py") == 0


# M3: a project Python script that starts a delegator, like its shell twin.
@pytest.mark.parametrize("runner", ["python3 tools/d.py", "./tools/d.py"])
def test_a_project_python_script_that_starts_a_multiplexer_is_blocked(
    project: Project, runner: str
) -> None:
    code = (
        "#!/usr/bin/env python3\nimport subprocess\nsubprocess.run(['tmux', 'new-session', '-d'])\n"
    )
    project.write("tools/d.py", code).chmod(0o755)
    assert DELEGATED_MSG in _reason(project, runner)


def test_a_project_python_script_that_only_names_a_multiplexer_is_allowed(
    project: Project,
) -> None:
    project.write("tools/p.py", "print('run it in tmux later')\n")
    assert _guard(project, "python3 tools/p.py") == 0


# M4: an opaque wrapper flag (env -S) hides a delegator too.
@pytest.mark.parametrize(
    "command",
    ['env -S "tmux new-session -d"', "env -S'claude -p x'", 'env --split-string="codex exec x"'],
)
def test_an_opaque_wrapper_flag_hiding_a_delegator_is_blocked(
    project: Project, command: str
) -> None:
    assert DELEGATED_MSG in _reason(project, command)


def test_an_opaque_wrapper_flag_without_a_delegator_is_allowed(project: Project) -> None:
    assert _guard(project, 'env -S "ruff check ."') == 0


# M5: a copy made and run on the same line is judged before it exists.
@pytest.mark.parametrize(
    "command",
    [
        "cp harness/_changelog.py y.py && python3 y.py consolidate --apply",
        "cat harness/_guard.py > g.py; python3 g.py seal 1.1.1",
    ],
)
def test_a_copy_of_a_sealer_run_on_the_same_line_is_blocked(project: Project, command: str) -> None:
    assert SEALED in _reason(project, command)


def test_a_missing_python_script_on_a_line_without_a_sealer_is_allowed(project: Project) -> None:
    assert _guard(project, "python3 tools/new.py --check") == 0


# m2: package runners and awk.
@pytest.mark.parametrize(
    "command",
    [
        "npx @openai/codex exec x",
        "bunx codex exec x",
        "uvx --from x claude -p x",
        "pipx run claude -p x",
        "awk 'BEGIN{system(\"tmux new-session -d\")}'",
    ],
)
def test_a_package_runner_or_awk_starting_a_delegator_is_blocked(
    project: Project, command: str
) -> None:
    assert DELEGATED_MSG in _reason(project, command)


def test_awk_running_a_sealer_is_blocked(project: Project) -> None:
    command = "awk 'BEGIN{system(\"./harness/review_with_codex.sh seal 1.1.1\")}'"
    assert SEALED in _reason(project, command)


@pytest.mark.parametrize(
    "command",
    [
        "npx prettier --check .",
        "uvx ruff check .",
        "pipx run cowsay hi",
        "awk '{print $1}' harness/_guard.py",
        "awk -F: '/seal/ {n++} END {print n}' harness/_legacy.py",
        "awk '{print}' < harness/_guard.py",
    ],
)
def test_package_runners_and_awk_stay_usable(project: Project, command: str) -> None:
    assert _guard(project, command) == 0


# m4: `env -C dir` runs the script from dir.
@pytest.mark.parametrize("command", ["env -C tools bash dev.sh", "env --chdir=tools sh dev.sh"])
def test_env_chdir_is_followed_to_the_script(project: Project, command: str) -> None:
    project.write("tools/dev.sh", "#!/bin/sh\nruff check .\ntmux new-session -d\n")
    assert DELEGATED_MSG in _reason(project, command)


def test_env_chdir_to_a_script_without_delegation_is_allowed(project: Project) -> None:
    project.write("tools/lint.sh", "#!/bin/sh\nruff check .\n")
    assert _guard(project, "env -C tools bash lint.sh") == 0


# Codex review of the fixes: a script written earlier on the same line is judged by the
# line (a link made there, a copy over an existing file); wrappers before xargs / find.
@pytest.mark.parametrize(
    "command",
    [
        "ln -s harness/review_with_codex.sh r.sh && bash r.sh seal 1.1.1",
        "ln -s harness/review_with_codex.sh r.sh && ./r.sh seal 1.1.1",
        "cp harness/_changelog.py tools/ok.py && python3 tools/ok.py consolidate --apply",
        "ln -sf harness/_changelog.py tools/ok.py; python3 tools/ok.py consolidate --apply",
    ],
)
def test_a_script_written_earlier_on_the_line_is_judged_by_the_line(
    project: Project, command: str
) -> None:
    project.write("tools/ok.py", "print('ok')\n")
    assert SEALED in _reason(project, command)


def test_an_existing_script_next_to_a_routine_gate_call_is_allowed(project: Project) -> None:
    project.write("tools/ok.py", "print('ok')\n")
    command = "python3 tools/ok.py && ./harness/review_with_codex.sh plan 1.1.1"
    assert _guard(project, command) == 0


@pytest.mark.parametrize(
    "command",
    [
        'echo x | xargs env -S "tmux new-session -d"',
        'find tools -name x -exec env -S "claude -p x" ;',
    ],
)
def test_an_opaque_wrapper_behind_xargs_or_find_is_blocked(project: Project, command: str) -> None:
    project.write("tools/x", "")
    assert DELEGATED_MSG in _reason(project, command)


def test_the_last_env_chdir_wins(project: Project) -> None:
    project.write("tools/dev.sh", "#!/bin/sh\ntmux new-session -d\n")
    assert DELEGATED_MSG in _reason(project, "env -C nowhere -C tools bash dev.sh")


@pytest.mark.parametrize(
    "command",
    [
        "command -pV codex",
        "awk '{print}' <<'EOF'\nsystem(\"tmux new-session -d\")\nEOF",
    ],
)
def test_lookups_and_awk_data_are_allowed(project: Project, command: str) -> None:
    assert _guard(project, command) == 0
