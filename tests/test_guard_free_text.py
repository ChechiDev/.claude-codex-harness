"""Bash guard: the free text of a harness script's argument is data, not code.

`python3 harness/_orchestrate.py note 3.3.23 doubt "pytest does not write it"` was refused
because the fail-closed rule for code the guard cannot read looked for write calls in the
whole line. A plain run of a harness script takes no code from the line; anything that can
bring code (options, stdin, the environment, a substitution, another file) keeps the rule.
Every command here is only passed to the guard, never run.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from conftest import TOOLKIT, Project, bash_payload
from i3a_helpers import BLOCKED, copy_toolkit, install_links, installed

ORCH = "python3 harness/_orchestrate.py"
CODE = "open('harness/x.py', 'w')"


def _guard(project: Project, command: str) -> tuple[int, str]:
    res = project.run("guard_bash.sh", bash_payload(command))
    assert res.returncode in (0, BLOCKED), res.stdout + res.stderr
    return res.returncode, res.stderr


@pytest.mark.parametrize(
    "command",
    [
        f'{ORCH} note 3.3.23 doubt "pytest does not write it"',
        f"{ORCH} note 3.3.23 doubt 'pytest does not write it'",
        f"{ORCH} note 3.3.23 doubt write",
        f'{ORCH} note 3.3 decision "keep it" --why "rename and remove would touch more"',
        f'{ORCH} note 3.3 decision "keep it" --why="copy, then replace"',
        f'{ORCH} answer 3.3 "do not move the file" --why "chmod is enough"',
        f'{ORCH} note 3.3 try "progress/plan_review_3.3.md does not say to write it"',
        f"{ORCH} note 3.3 try 'harness/gate.sh calls `write` and $(rm x)'",
        f'{ORCH} note 3.3 try "a \\"quoted\\" write; then > nothing"',
        f'{ORCH} note 3.3 try "first line\nthen write the second"',
        'python3 harness/_contract.py contract-propose --reason "write the new rule"',
        'python3 ./harness/_orchestrate.py note 3.3 doubt "who will write it"',
        f'python3 {TOOLKIT}/lib/_orchestrate.py note 3.3 doubt "who will write it"',
        f"{ORCH} note 3.3 doubt 'write it in ~/notes'",
        f'{ORCH} note 3.3 doubt \\\n  "who will write it"',
        f'{ORCH} note 3.3 doubt "who will write it" > /dev/null 2>&1',
        f'{ORCH} note 3.3 doubt "do not write PYTHONPATH"',
        f"{ORCH} note 3.3 doubt 'write << and $[x] and $HOME (all of it) & more'",
        f'{ORCH} note 3.3 doubt "it\'s \\$5 to write; no \\`tick\\`"',
        f"{ORCH} note 3.3 doubt 'write' || echo failed",
        f"{ORCH} note 3.3 doubt 'write *.txt and {{a,b}}'",
    ],
)
def test_free_text_of_a_harness_command_passes(
    project: Project, tmp_path: Path, command: str
) -> None:
    """The words of an argument are not a write."""
    installed(project, tmp_path)
    code, err = _guard(project, command)
    assert code == 0, err


@pytest.mark.parametrize(
    "command",
    [
        # code on the line
        f'python3 -c "{CODE}"',
        f'python3 -c "{CODE}" harness/_orchestrate.py note 3.3 doubt x',
        f"python3 - <<'EOF'\n{CODE}\nEOF",
        f'{ORCH} note 3.3 doubt "it does not write" && python3 -c "{CODE}"',
        f'python3 -c "{CODE}"; {ORCH} note 3.3 doubt "it does not write"',
        "perl -e 'unlink \"harness/x.py\"'",
        f'perl harness/_orchestrate.py note "{CODE} write"',
        # redirections and file verbs next to the text
        f'{ORCH} note 3.3 doubt "it does not write" > harness/x.py',
        f'{ORCH} note 3.3 doubt "it does not write" >> .claude/settings.json',
        f'{ORCH} note 3.3 doubt "it does not write" | tee harness/x.py',
        f'{ORCH} note 3.3 doubt "it does not write"; rm harness/x.py',
        # a substitution inside the argument runs
        f'{ORCH} note 3.3 doubt "$(rm harness/x.py)"',
        f'{ORCH} note 3.3 doubt "`rm harness/x.py`"',
        f'{ORCH} note 3.3 doubt "$(echo x > harness/x.py)"',
        f"{ORCH} note 3.3 doubt \"$(perl -e 'unlink q(harness/x.py)')\"",
        f"""{ORCH} note 3.3 doubt "$(python3 -c 'open("harness/x.py", "w")')\"""",
        f"{ORCH} note 3.3 doubt <(rm harness/x.py)",
        f'{ORCH} note 3.3 doubt "$TEXT does not write"',
        # the interpreter may take code from elsewhere
        f'python3 -i harness/_orchestrate.py note "{CODE}"',
        f'echo "{CODE}" | python3 -i harness/_orchestrate.py',
        f'python3 harness/_orchestrate.py note x <<< "{CODE}"',
        f"python3 harness/_orchestrate.py note x <<'EOF'\n{CODE}\nEOF",
        f"python3 harness/_orchestrate.py note write < code.txt; echo {ORCH}",
        f'PYTHONINSPECT=1 {ORCH} note "{CODE}"',
        f'PYTHONPATH=/tmp/x {ORCH} note "{CODE}"',
        f'export PYTHONPATH=/tmp/x; {ORCH} note "{CODE}"',
        f"env PYTHONINSPECT=1 bash -c '{ORCH} note \"it does not write\"'",
        f'source ./env.sh; {ORCH} note "{CODE}"',
        f'python3 -m pdb harness/_orchestrate.py note "{CODE}"',
        f'python3 <(cat code.txt) harness/_orchestrate.py "{CODE}"',
        f"eval python3 <(cat code.txt) harness/_orchestrate.py '\"{CODE}\"'",
        f'X= {ORCH} note "{CODE}"',
        f'X=1 {ORCH} note "{CODE}"',
        f'X="$(date)" {ORCH} note "{CODE}"',
        f"X=1 bash -c '{ORCH} note \"it does not write\"'",
        f'timeout 5 {ORCH} note "{CODE}"',
        f'export PY"THON"PATH=/tmp/x; {ORCH} note "{CODE}"',
        f'X=PYTHONPATH=/tmp/x; export $X; {ORCH} note "$X" "{CODE}"',
        f'export PYTHONPATH=/tmp/x; {ORCH} note "PYTHONPATH" "{CODE}"',
        f'python2 harness/_orchestrate.py note "{CODE}"',
        f'python3 harness/gate.sh "{CODE}"',
        f"xargs bash -c '{ORCH} note write'",
        f"find docs -exec bash -c '{ORCH} note write' \\;",
        f"git -c alias.x='!{ORCH} note write' x",
        f"{ORCH} note write *.txt",
        f"{ORCH} note write {{a,b}}",
        f'export PATH=/tmp/x; {ORCH} note "{CODE}"',
        f"{ORCH} note write ~/notes",
        f"{ORCH} note write > >(cat)",
        f'{ORCH} note write > "$(date).log"',
        # an earlier command may change what `python3` or the shell does
        f"bash -c '{ORCH} harness/x.py write'",
        f"eval '{ORCH} harness/x.py write'",
        f"""bash -c 'echo "$''[PATH=1]"; {ORCH} harness/x.py write'""",
        f"hash -p /usr/bin/touch python3; {ORCH} harness/x.py write",
        f"builtin hash -p /usr/bin/touch python3; {ORCH} harness/x.py write",
        f"! hash -p /usr/bin/touch python3; {ORCH} harness/x.py write",
        f"time -p hash -p /usr/bin/touch python3; {ORCH} harness/x.py write",
        f"PATH[0]=/tmp/bin; {ORCH} harness/x.py write",
        f"PATH+=:/tmp/bin; {ORCH} harness/x.py write",
        f"PATH[0]+=/tmp/bin; {ORCH} harness/x.py write",
        f"path=(/tmp/bin); {ORCH} harness/x.py write",
        f'echo "${{BASH_CMDS[python3]:=/usr/bin/touch}}"; {ORCH} harness/x.py write',
        f"echo x > ${{LOG:=/tmp/x}}; {ORCH} harness/x.py write",
        f"echo $((PATH=1)); {ORCH} harness/x.py write",
        f'echo "$[PATH=1]"; {ORCH} harness/x.py write',
        f'echo "$\\\n[PATH=1]"; {ORCH} harness/x.py write',
        f'{ORCH} note write "$[X=1]"',
        f"({ORCH} harness/x.py write)",
        # Bash splits the words elsewhere than the lexer
        "python3 \rharness/_orchestrate.py harness/x.py write",
        "python3 \u0662>/dev/null harness/_orchestrate.py harness/x.py write",
        "python3 99999999999999999999>/dev/null harness/_orchestrate.py harness/x.py write",
        f'{ORCH} note write "$\\\nHOME"',
        f'{ORCH} note write $"text"',
        "python3 > \\\nother.py harness/_orchestrate.py harness/x.py write",
        "python3 > \\\n other.py harness/_orchestrate.py harness/x.py write",
        f'{ORCH} note "wri\\\nte" write',
        f"{ORCH} note write &> harness.log",
        f"{ORCH} note write <> input.txt",
        f"{ORCH} note $'a\\''; touch harness/x.py; echo '",
        f"alias python3=touch; {ORCH} harness/x.py write",
        f'python3() {{ touch "$2"; }}; {ORCH} harness/x.py write',
        f'function python3 {{ touch "$2"; }}; {ORCH} harness/x.py write',
        f"trap 'touch x' DEBUG; {ORCH} note write",
        f"$H -p /usr/bin/touch python3; {ORCH} harness/x.py write",
        f"PATH=/tmp/bin:$PATH; bash -c '{ORCH} note write'",
        f"X=1; {ORCH} note write",
        # another program or script
        f'./python3 harness/_orchestrate.py note "{CODE}"',
        f'python3 /tmp/other.py "{CODE}"',
        "python3 /tmp/other.py harness/x.py write",
        f'python3 harness/missing.py "{CODE}"',
        f'python3 "$S" harness/_orchestrate.py "{CODE}"',
        f'cd "$D"; {ORCH} note "{CODE}"',
        # a harness script that runs a program its arguments name
        f'python3 harness/_session_launch.py 3.3 --hook perl --prompt "{CODE}"',
    ],
)
def test_real_writes_stay_blocked(project: Project, tmp_path: Path, command: str) -> None:
    """What can write a harness file is refused as before."""
    installed(project, tmp_path)
    code, err = _guard(project, command)
    assert code == BLOCKED, err


def test_a_link_to_a_harness_script_keeps_the_rule(project: Project, tmp_path: Path) -> None:
    """Only the harness's own path is trusted: a link may point elsewhere when it runs."""
    installed(project, tmp_path)
    (project.root / "tool.py").symlink_to(TOOLKIT / "lib" / "_orchestrate.py")
    code, err = _guard(project, 'python3 tool.py note 3.3 doubt "write harness/x.py"')
    assert code == BLOCKED, err


@pytest.mark.parametrize("move", ["cd {root} &&", "cd '{root}';", 'cd "{root}"\n'])
def test_free_text_passes_after_plain_commands(project: Project, tmp_path: Path, move: str) -> None:
    """A `cd` to the project and other harness runs change nothing for the next one."""
    installed(project, tmp_path)
    note = f'{ORCH} note 3.3 doubt "who will write it"'
    code, err = _guard(project, f"{move.format(root=project.root)} {note} && {note} | tail -1; ls")
    assert code == 0, err


@pytest.mark.parametrize("command", ["cd {root} ", ""], ids=["of cd", "alone"])
def test_an_earlier_here_doc_keeps_the_rule(project: Project, tmp_path: Path, command: str) -> None:
    """Bash expands its body, which may assign a variable."""
    installed(project, tmp_path)
    before = command.format(root=project.root) + "<<EOF\n${PATH:=/tmp/x}\nEOF\n"
    code, err = _guard(project, f"{before}python3 {TOOLKIT}/lib/_orchestrate.py harness/x.py write")
    assert code == BLOCKED, err


@pytest.mark.parametrize(
    "move",
    [
        "cd {lib} > /dev/null/missing;",
        "cd {lib} >&7;",
        "cd {lib} extra;",
        "python3 -c 'exit(1)' &&\ncd {lib};",
        "python3 -c 'exit(1)' && cd {lib};",
        "cd {lib} |",
        "cd {lib} ||",
        "cd {lib} &",
    ],
)
def test_a_cd_that_may_not_happen_keeps_the_rule(
    project: Project, tmp_path: Path, move: str
) -> None:
    """Bash stays where it was, where another script may have the name."""
    installed(project, tmp_path)
    command = f"{move.format(lib=f'{TOOLKIT}/lib')} python3 _orchestrate.py harness/x.py write"
    code, err = _guard(project, command)
    assert code == BLOCKED, err


@pytest.mark.parametrize("end", [";", "\n"], ids=["semicolon", "newline"])
@pytest.mark.parametrize("target", ["missing", "a_file"])
def test_a_cd_to_no_directory_keeps_the_rule(
    project: Project, tmp_path: Path, target: str, end: str
) -> None:
    """Bash stays in the project, so `../harness` is outside it."""
    installed(project, tmp_path)
    (project.root / "a_file").write_text("")
    script = "../harness/_orchestrate.py"
    command = f"cd {project.root}/{target}{end} python3 {script} harness/x.py write"
    code, err = _guard(project, command)
    assert code == BLOCKED, err


def test_a_cd_through_a_broken_link_keeps_the_rule(project: Project, tmp_path: Path) -> None:
    """The link leads to the toolkit only if `missing/..` is normalized; Bash does not."""
    installed(project, tmp_path)
    (project.root / "broken").symlink_to(f"{TOOLKIT}/lib/missing/..")
    command = f"cd {project.root}/broken; python3 _orchestrate.py harness/x.py write"
    code, err = _guard(project, command)
    assert code == BLOCKED, err


def test_an_alias_of_a_script_that_starts_programs_keeps_the_rule(tmp_path: Path) -> None:
    """The name of the file that runs counts, not the one of a link to it."""
    toolkit = copy_toolkit(tmp_path / "toolkit")
    (toolkit / "lib" / "alias.py").symlink_to("_session_launch.py")
    root = tmp_path / "proj"
    root.mkdir()
    install_links(root, toolkit)
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(root)}
    codes = [
        subprocess.run(
            ["bash", str(toolkit / "lib" / "guard_bash.sh")],
            input=json.dumps(bash_payload(f"python3 harness/{name} note write")),
            cwd=root, env=env, text=True, capture_output=True, check=False,
        ).returncode
        for name in ("_orchestrate.py", "_session_launch.py", "alias.py")
    ]  # fmt: skip
    assert codes == [0, BLOCKED, BLOCKED]


def test_a_quoted_tilde_is_not_the_home(project: Project, tmp_path: Path) -> None:
    """Bash keeps it: the script is under a directory named `~`."""
    installed(project, tmp_path)
    project.env["HOME"] = str(project.root)
    code, err = _guard(project, "python3 '~/harness/_orchestrate.py' harness/x.py write")
    assert code == BLOCKED, err


@pytest.mark.parametrize(
    "moves",
    [
        "cd ../other;",
        "cd ../other; false && cd ../proj;",
        "cd ../other; (cd ../proj);",
        "cd ../other; cd ../proj;",
        "cd ../other; true || cd ../proj;",
        "pushd ../other;",
        "chdir ../other;",
        "cd sub/link/.. &&",  # Bash goes to sub/, where the link is spelled
        "CDPATH=../other; cd . &&",
        "cd .. && cd proj &&",
    ],
)
def test_the_harness_of_another_directory_keeps_the_rule(
    project: Project, tmp_path: Path, moves: str
) -> None:
    """A `harness/` that is not this toolkit's is not the harness."""
    installed(project, tmp_path)
    other = project.root.parent / "other" / "harness"
    other.mkdir(parents=True)
    (other / "_orchestrate.py").write_text("")
    (project.root / "child").mkdir()
    (project.root / "sub").mkdir()
    (project.root / "sub" / "link").symlink_to(project.root / "child")
    code, err = _guard(project, f'{moves} {ORCH} note 3.3 doubt "it does not write"')
    assert code == BLOCKED, err
