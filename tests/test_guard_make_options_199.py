"""Issue #199: the make targets that settings.json runs without a prompt or outside the
sandbox accept only their documented form. make takes options and variables that act before
harness.mk is read (`--eval`, `-f`, `N:=$(shell …)`, `SHELL=`), so the guard judges the
command line."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import _guard
import pytest
from conftest import TOOLKIT, Project, bash_payload

BLOCKED = 2
SETTINGS = json.loads((TOOLKIT / "settings.json").read_text("utf-8"))
PRINT = "0" * 40

DOCUMENTED = [
    "make issue N=14",
    "make issue N=14 PRIORITY=now",
    "make issue PRIORITY=backlog N=14",
    "make issue N='14' PRIORITY=\"next\"",
    "make issue N=14                      # queue it (PRIORITY=now|next|backlog)",
    "make issue",  # make itself says that N is missing
    "make issue N=14 \\\n  PRIORITY=now",
    "make issue &>/dev/null N=14",
    "make issue-start N=14",
    "make issue-new",
    "make plan",
    "make plan && make check",
    "make parallel-start T=1.5",
    "make parallel-start T=1.5 FOR=bea-2",
    "make parallel-start T=ISS-14",
    "make parallel-join T=1.5",
    "make parallel-update",
    "make parallel-update SHOW=1",
    f"make parallel-update APPROVED={PRINT}",
    "make parallel-release",
    "make parallel-release ABANDON=1.5",
    "make parallel-release ABANDON=ISS-14",
    "make checks-propose",
    "make issue-new 2>&1 | tail -3",
    "timeout 600 make parallel-update",
    "make issue-start N=14 && make check",
]

ARGUMENTS = [
    "--eval='$(shell touch hacked)'",
    "--eval 'x:;touch hacked'",
    "-f other.mk",
    "-fother.mk",
    "--file=other.mk",
    "-C other",
    "-I other",
    "-n",
    "-j4",
    "-- FOO=1",
    "PATH=/tmp/x",
    "SHELL=/tmp/x",
    ".SHELLFLAGS=-c",
    "MAKEFLAGS=--eval=x",
    "MAKEFILES=other.mk",
    "FOO='$(shell touch hacked)'",
    "N:='$(shell touch hacked)'",
    "N::=1",
    "N+=1",
    "N?=1",
    "N!='touch hacked'",
    "'N = 1'",
    "N='$(shell touch hacked)'",
    "N='`touch hacked`'",
    'N="$(cat n)"',
    "N=$UNKNOWN",
    "$UNKNOWN",
    "N={1,--eval=x}",
    "N=*",
    "check",
    "Makefile",
]
TARGETS = [
    "issue",
    "issue-start",
    "issue-new",
    "parallel-start",
    "parallel-join",
    "parallel-update",
    "parallel-release",
    "checks-propose",
]

ENVIRONMENT = [
    "MAKEFLAGS='--eval=$(shell touch hacked)' {}",
    "MAKEFLAGS= {}",
    "MAKEFILES=other.mk {}",
    "GNUMAKEFLAGS=-fother.mk {}",
    "PATH=/tmp/x:$PATH {}",
    "MAKEFLAGS+=--eval=x {}",
    "env MAKEFILES=other.mk {}",
    "timeout 60 env PATH=/tmp/x {}",
    "export MAKEFILES=other.mk; {}",
    "export MAKEFILES; {}",
    "PATH=/tmp/x; {}",
    "PATH+=:/tmp/x; {}",
    "PATH=/tmp/x && {}",
    "declare -x MAKEFILES=other.mk; {}",
    "read -r PATH < f; {}",
]

SHAPES = [
    "true; {}",
    "true && {}",
    "true | {}",
    "( {} )",
    "{{ {}; }}",
    "if {}; then true; fi",
    "if true; then {}; fi",
    "while true; do {}; done",
    "! {}",
    "timeout 60 {}",
    "timeout -k 5 60 {}",
    "time {}",
    "nice -n 5 {}",
    "nohup {}",
    "stdbuf -oL {}",
    "command {}",
    'bash -c "{}"',
    'eval "{}"',
    "echo $({})",
    "coproc {}",
    "function f {{ {}; }}",
    "f() {{ {}; }}",
    "case a in a) {};; esac",
    "cat <<'E'\nit's\nE\n{}",
    # quotes that the guard's lexer pairs differently from Bash
    "echo $'\\'' ; {}",
    'echo "${{x:-\'}}"; {}; echo "\'"',
    "echo $'\\'<<E\\n'\n{}\nE\n",
    "echo \"$(cat <<E\nit's\nE\n)\"; {} '",
]


def _judge(command: str) -> str | None:
    """What the guard says, in process: None when it lets the command through."""
    try:
        _guard.guard_bash(bash_payload(command))
    except _guard.Blocked as blocked:
        return str(blocked)
    return None


@pytest.mark.parametrize("command", DOCUMENTED)
def test_the_documented_forms_pass(command: str) -> None:
    assert _judge(command) is None


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("argument", ARGUMENTS)
def test_any_other_argument_is_refused(target: str, argument: str) -> None:
    message = _judge(f"make {target} {argument}")
    assert message is not None and f"make {target}" in message, message


@pytest.mark.parametrize("argument", ["--eval=x", "-f other.mk", "FOO=1", "N=14", "$UNKNOWN"])
def test_plan_takes_no_option_or_variable(argument: str) -> None:
    message = _judge(f"make plan {argument}")
    assert message is not None and "make plan" in message, message


@pytest.mark.parametrize("target", [*TARGETS, "plan"])
@pytest.mark.parametrize("line", ENVIRONMENT)
def test_variables_in_the_environment_are_refused(target: str, line: str) -> None:
    message = _judge(line.format(f"make {target}"))
    assert message is not None and f"make {target}" in message, message


@pytest.mark.parametrize("shape", SHAPES)
def test_the_shape_of_the_line_hides_nothing(shape: str) -> None:
    assert _judge(shape.format("make issue N=14 --eval=x")) is not None


@pytest.mark.parametrize(
    "command",
    [
        "make issue \\\n  --eval=x",
        "make 'issue' N=14 --eval=x",
        "\\make issue N=14 --eval=x",
        "'make' iss\"ue\" N=14 --eval=x",
        "make  issue\t--eval=x",
        "make \\\n issue --eval=x",
        "\\\nmake issue --eval=x",
        "timeout \\\n 5 make issue --eval=x",
        "echo x | xargs \\\n -n 1 make issue",
        "echo x | timeout 5 xargs make issue",
        "MAKEFLAGS=x &>log make issue",
        "MAKEFLAGS+=x make issue",
        "MAKEFLAGS[0]=x make issue",
        "gmake issue --eval=x",
        "/usr/bin/make issue --eval=x",
        "echo --eval=x | xargs make issue N=14",
        "echo --eval=x | xargs make plan",
        "make issue N=14 &>/dev/null --eval=x",
        "make issue N=14 &>>log --eval=x",
        "make issue N=14 3>&2 &>/dev/null --eval=x",
        "make issue N=14 <(true)",
        "make plan <(true)",
        "make plan <(true) > >(cat)",
        "echo --eval=x | xargs -n1 timeout 5 make issue",
        "echo x | xargs -I{} make issue N={}",
    ],
)
def test_other_spellings_are_refused(command: str) -> None:
    assert _judge(command) is not None


@pytest.mark.parametrize(
    "command",
    [
        # no rule of settings.json matches these: they ask the human or stay sandboxed
        "make -n issue N=14",
        "make -f harness/harness.mk parallel-update",
        "make N=14 issue",
        "make plan check",
        "make plan Makefile",
        "make plan &>/dev/null; make check",
        "make plan & FOO=1 make check",
        "make check",
        "make verify -k",
        "make lint LINT_FILES=src/a.py",
        "make status-export STATUS_ARGS='--out status.html'",
        "FOO=1 make check",
        "source .venv/bin/activate && make plan",
        # a mention is not a call
        "echo make issue --eval=x",
        "grep -rn 'make issue --eval' docs",
        "git log --grep 'make plan FOO=1'",
        "cat > notes.md <<'E'\nRun make issue --eval=x, it's `make plan`\nE",
        "gh pr create --body \"$(cat <<'E'\nRun make issue N=14 -s, it's fine\nE\n)\"",
        "echo $'a\\tb' && make plan",
        # what comes after, or belongs to another command, does not reach make
        "make plan; FOO=1 make check",
        "FOO=1 true; make plan",
        "FOO+=1 true; make plan",
        "echo '${x:-\"make issue\"}'",
        "echo \"${x:-y}\" 'make issue --eval=x'",
        "out=$(make issue-new)",
    ],
)
def test_what_the_rules_do_not_cover_is_left_alone(command: str) -> None:
    assert _judge(command) is None


@pytest.mark.parametrize(
    "command",
    [
        "rm &>/dev/null -r tests/acceptance",
        "rm -r &>>log tests/acceptance",
        "rm &>a x &>b -r tests/acceptance",
        "git &>/dev/null commit -m x",
        "bash &>/dev/null -c 'git commit -m x'",
        # what sh runs, which reads `&` and then `>log git commit`: refused as before
        "echo x &>log git commit -m x",
        "git commit &>log --dry-run",
    ],
)
def test_words_after_an_ampersand_redirection_belong_to_the_command(command: str) -> None:
    assert _judge(command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "make check &>/dev/null",
        "cd docs &>/dev/null && ls",
        "make check &>/dev/null\nmake plan",
        "true &&>log ls",
        "&>log make plan",
        "grep &>/dev/null -q x README.md",
    ],
)
def test_an_ampersand_redirection_alone_changes_nothing(command: str) -> None:
    assert _judge(command) is None


def test_a_project_script_is_not_judged(project: Project) -> None:
    """Running it is no `make issue …` call: the permission rules see `./queue.sh`."""
    (project.root / "queue.sh").write_text("#!/bin/sh\nPRIORITY=now make issue N=$1 -s\n")
    res = project.run("guard_bash.sh", bash_payload("sh ./queue.sh 14"))
    assert res.returncode == 0, res.stderr


def _rule_targets() -> set[str]:
    """The make targets that settings.json leaves out of the sandbox, and those it allows
    with any argument."""
    excluded = SETTINGS["sandbox"]["excludedCommands"]
    allowed = [r[len("Bash(") : -1] for r in SETTINGS["permissions"]["allow"]]
    open_ended = [r.removesuffix(":*") for r in allowed if r.endswith(":*")]
    return {r.split()[1] for r in [*excluded, *open_ended] if r.startswith("make ")}


def test_every_make_target_with_a_wide_rule_has_its_form() -> None:
    """`make lint:*` stays inside the sandbox, and the linter runs project code anyway."""
    assert _rule_targets() - {"lint"} == set(_guard.MAKE_FORMS)


def test_the_hook_refuses_and_shows_the_form(project: Project) -> None:
    res = project.run("guard_bash.sh", bash_payload("make issue N=14 --eval='$(shell id)'"))
    assert res.returncode == BLOCKED
    assert "make issue N=<n> [PRIORITY=now|next|backlog]" in res.stderr
    assert project.run("guard_bash.sh", bash_payload("make issue N=14")).returncode == 0


@pytest.mark.parametrize("argument", ["--eval=$(shell touch hacked)", "N:=$(shell touch hacked)"])
def test_make_does_run_what_the_guard_refuses(tmp_path: Path, argument: str) -> None:
    """Why the fix is not in harness.mk: make runs these before any recipe."""
    (tmp_path / "Makefile").write_text(f"include {TOOLKIT}/lib/harness.mk\n")
    subprocess.run(["make", "-n", "issue", argument], cwd=tmp_path, capture_output=True)
    assert (tmp_path / "hacked").exists()
