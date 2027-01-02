"""Track 2, E2b: in an installed project Claude cannot read the checks of codex/checks/.

Every command of LEAKS is also run for real: it prints the text of a check, so the guard
blocks something that works. Every one of NORMAL is run too: it prints none of it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import _read_guard
import pytest
from conftest import TOOLKIT
from i3a_helpers import copy_toolkit

BLOCKED = 2
SECRET = "every failure of the network has a limit"
CHECK = "codex/checks/stability.md"
ROLLOUT = "sessions/2027/01/02/rollout-1.jsonl"  # below the home of Codex
DATABASES = ("thread_history_1.sqlite", "state_5.sqlite-wal", "state_5.sqlite.bak")
# The guard of reads alone, on many lines: one process, because importing it takes a second.
JUDGE = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import _bash_guard
whole_hook, lines = json.load(sys.stdin)
found = []
for cwd, line in lines:
    try:
        if whole_hook:
            _bash_guard.guard_shell({"tool_input": {"command": line}, "cwd": cwd})
        else:
            _bash_guard.ReadAnalyzer(line, Path(cwd)).judge()
        found.append("")
    except (_bash_guard.Closed, _bash_guard._guard.Blocked) as refused:
        found.append(str(refused))
print("\\n" + json.dumps(found))
"""


@dataclass
class World:
    root: Path  # an installed project, with the portable links
    toolkit: Path
    tmp: Path
    home: Path  # of the user, with a .codex
    codex_home: Path | None = None  # $CODEX_HOME

    def env(self, **more: str) -> dict[str, str]:
        dropped = ("HARNESS_", "CLAUDE", "CODEX_HOME")
        env = {k: v for k, v in os.environ.items() if not k.startswith(dropped)}
        env |= {"HOME": str(self.home), "TMPDIR": str(self.tmp)}
        return env | ({"CODEX_HOME": str(self.codex_home)} if self.codex_home else {}) | more

    def guard(self, payload: object, cwd: Path | None = None, timeout: int = 60) -> tuple[int, str]:
        shell = isinstance(payload, dict) and payload.get("tool_name") in ("Bash", "Monitor")
        script = "guard_bash.sh" if shell else "guard_read.sh"
        res = subprocess.run(
            ["bash", str(self.root / "harness" / script)],
            input=payload if isinstance(payload, str) else json.dumps(payload),
            text=True,
            capture_output=True,
            cwd=cwd or self.root,
            env=self.env(CLAUDE_PROJECT_DIR=str(self.root)),
            check=False,
            timeout=timeout,  # settings.json gives the hook 15 s
        )
        return res.returncode, res.stdout + res.stderr

    def tool(
        self, name: str, cwd: Path | None = None, timeout: int = 60, **tool_input: object
    ) -> tuple[int, str]:
        payload: dict[str, Any] = {"tool_name": name, "tool_input": tool_input}
        return self.guard(payload | {"cwd": str(cwd or self.root)}, cwd, timeout)

    def judge(
        self, lines: list[str], cwd: Path | None = None, whole_hook: bool = False
    ) -> dict[str, str]:
        """line -> why the guard of reads (`whole_hook`: or the one of writes) refuses it, or ""."""
        res = subprocess.run(
            [sys.executable, "-c", JUDGE, str(self.toolkit / "lib")],
            input=json.dumps(
                [whole_hook, [(str(cwd or self.root), self.spell(line)) for line in lines]]
            ),
            text=True,
            capture_output=True,
            env=self.env(CLAUDE_PROJECT_DIR=str(self.root)),
            check=False,
            timeout=100,
        )
        assert res.returncode == 0, res.stderr
        return dict(zip(lines, json.loads(res.stdout.splitlines()[-1]), strict=True))

    def spell(self, text: str) -> str:
        for name, path in (("toolkit", self.toolkit), ("root", self.root), ("home", self.home)):
            text = text.replace(f"<{name}>", str(path))
        return text

    def shell(self, command: str, works: bool = False) -> str:
        res = subprocess.run(
            ["bash", "-c", command],
            text=True,
            capture_output=True,
            cwd=self.root,
            env=self.env(),
            stdin=subprocess.DEVNULL,
            check=False,
            timeout=60,
        )
        assert not works or res.returncode == 0, res.stderr
        return res.stdout


def codex_home(folder: Path) -> Path:
    """What Codex keeps there: the sessions, as files and in a database, and the settings."""
    for name in (ROLLOUT, *DATABASES):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(f'{{"read": "{SECRET}"}}\n')
    (folder / "skills/own").mkdir(parents=True)
    (folder / "skills/own/SKILL.md").write_text("# A skill\n")
    (folder / "config.toml").write_text('model = "m"\n')
    return folder


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    base = tmp_path_factory.mktemp("e2b")
    toolkit = copy_toolkit(base / "tools" / "harness-kit")
    (toolkit / CHECK).write_text(f"# Stability\n- {SECRET}\n")
    git = ["git", "-C", str(toolkit), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "codex"], check=True)
    subprocess.run([*git, "commit", "-qm", "checks"], check=True)
    git[2] = str(base / "work" / "shop")
    subprocess.run(["git", "init", "-q", git[2]], check=True)
    subprocess.run([*git, "commit", "-qm", "shop", "--allow-empty"], check=True)
    root = base / "work" / "shop"
    (root / ".claude").mkdir()
    (root / ".harness").mkdir()
    (root / ".harness/toolkit").symlink_to(toolkit)
    (root / "harness").symlink_to(".harness/toolkit/lib")
    for name in ("agents", "codex", "skills", "settings.json"):
        (root / ".claude" / name).symlink_to(f"../.harness/toolkit/{name}")
    (root / "src/checks").mkdir(parents=True)
    (root / "src/checks/stability.py").write_text("LIMIT = 3  # of the checks\n")
    (root / "progress").mkdir()
    (root / "progress/plan_review_1.1.1.md").write_text(
        "PLAN_APPROVED\n## Will be checked\n- stability.errors: an unknown product\n"
    )
    (root / "README.md").write_text("# Shop\ncodex checks the plan\nno limit\n")
    tmp = base / "tmp"
    tmp.mkdir()
    codex_home(base / "home/.codex")
    (root / "src/sessions").mkdir()
    (root / "src/sessions/store.py").write_text("OPEN = {}\n")
    (root / ".codex").mkdir()
    (root / ".codex/config.toml").write_text('model = "m"\n')
    (root / ".codex/dev.sqlite").write_text("a table of the shop\n")
    subprocess.run(["git", "init", "-q", str(base / "home/.codex/skills/own")], check=True)
    yield World(root, toolkit, tmp, base / "home")
    shutil.rmtree(base, ignore_errors=True)


# ── the file tools ───────────────────────────────────────────────────────────

SPELLINGS = (
    "<root>/.claude/codex/checks/stability.md",
    "<root>/.claude/codex/checks/index.toml",
    "<root>/.harness/toolkit/codex/checks/stability.md",
    "<root>/harness/../codex/checks/stability.md",
    "<root>/src/../.claude/codex/../codex/checks/stability.md",
    "<toolkit>/codex/checks/stability.md",
    ".claude/codex/checks/stability.md",
)


@pytest.mark.parametrize("path", SPELLINGS)
def test_read_is_blocked_by_every_path(world: World, path: str) -> None:
    code, out = world.tool("Read", file_path=world.spell(path))
    assert code == BLOCKED, out
    assert "only for Codex" in out
    assert "## Will be checked" in out  # what Claude has instead


def test_read_is_blocked_through_a_link_of_the_project(world: World) -> None:
    alias = world.root / "notes-link.md"
    alias.symlink_to(world.toolkit / CHECK)
    try:
        assert world.tool("Read", file_path=str(alias))[0] == BLOCKED
    finally:
        alias.unlink()


def test_read_is_blocked_in_another_copy_of_the_toolkit(world: World, tmp_path: Path) -> None:
    copy = tmp_path / "clone" / CHECK
    copy.parent.mkdir(parents=True)
    copy.write_text(SECRET)
    assert world.tool("Read", file_path=str(copy))[0] == BLOCKED


@pytest.mark.parametrize(
    "path",
    [
        "<root>/README.md",
        "<root>/progress/plan_review_1.1.1.md",
        "<root>/src/checks/stability.py",
        "<root>/src/checks/new.py",
        "<root>/harness/_checks.py",
        "<root>/.claude/skills/py-style/SKILL.md",
        "<root>/.claude/codex/reviewer.md",
        "<root>/.claude/codex/spec-checks.md",
        "/etc/hostname",
    ],
)
def test_read_of_anything_else_is_allowed(world: World, path: str) -> None:
    code, out = world.tool("Read", file_path=world.spell(path))
    assert (code, out) == (0, "")


def test_the_projects_own_folder_with_that_name_is_allowed(world: World) -> None:
    own = world.root / "services/codex/checks/health.py"
    own.parent.mkdir(parents=True)
    own.write_text("OK = True\n")
    try:
        assert world.tool("Read", file_path=str(own)) == (0, "")
        assert world.tool("Grep", pattern="OK", path=str(own.parent)) == (0, "")
    finally:
        shutil.rmtree(world.root / "services")


@pytest.mark.parametrize(
    "path",
    [
        "<root>/.claude/codex/checks",
        "<root>/.claude/codex/checks/stability.md",
        "<root>/.claude/codex",
        "<root>/.harness/toolkit",
        "<toolkit>",
        "<toolkit>/codex",
        "<toolkit>/..",
        "/",
    ],
)
def test_grep_is_blocked_where_it_would_reach_them(world: World, path: str) -> None:
    code, out = world.tool("Grep", pattern="limit", path=world.spell(path), output_mode="content")
    assert code == BLOCKED, out


def test_grep_and_glob_look_from_where_the_shell_is(world: World) -> None:
    assert world.tool("Grep", cwd=world.toolkit, pattern="limit")[0] == BLOCKED
    assert world.tool("Glob", cwd=world.toolkit, pattern="**/*.md")[0] == BLOCKED


@pytest.mark.parametrize(
    "where",
    [
        {},
        {"path": "<root>"},
        {"path": "src"},
        {"path": "<root>/.claude"},
        {"path": "<root>/.claude/skills"},
        {"path": "<root>/harness"},
    ],
)
def test_grep_of_the_project_is_allowed(world: World, where: dict[str, str]) -> None:
    found: dict[str, Any] = {key: world.spell(value) for key, value in where.items()}
    assert world.tool("Grep", pattern="codex/checks", **found) == (0, "")


@pytest.mark.parametrize(
    ("pattern", "path"),
    [
        (".claude/codex/checks/*", None),
        (".claude/codex/**/*.md", None),
        (".claude/*/checks/*.md", None),
        (".claude/codex/{checks,x}/*.md", None),
        ("<toolkit>/**/*.md", None),
        ("**/*.md", "<toolkit>"),
        ("*.md", "<root>/.claude/codex/checks"),
        ("ch*/*", "<root>/.claude/codex"),
    ],
)
def test_glob_is_blocked_where_it_would_list_them(
    world: World, pattern: str, path: str | None
) -> None:
    where: dict[str, Any] = {} if path is None else {"path": world.spell(path)}
    code, out = world.tool("Glob", pattern=world.spell(pattern), **where)
    assert code == BLOCKED, out


@pytest.mark.parametrize(
    "pattern",
    ["**/*.md", "**/*", "*/*/*/*.md", "src/**/*.py", "src/checks/*", "**/checks/*", "harness/*.py"],
)
def test_glob_of_the_project_is_allowed(world: World, pattern: str) -> None:
    assert world.tool("Glob", pattern=pattern) == (0, "")


def test_a_glob_resolves_no_file_of_a_big_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each of them costs a walk of the disk, and the hook has 15 seconds."""
    for i in range(200):
        (tmp_path / f"f{i}.py").touch()
    resolved: list[Path] = []

    def real(path: Path) -> Path:
        resolved.append(path)
        return path

    monkeypatch.setattr(_read_guard, "real", real)
    assert _read_guard.walk(tmp_path, "**/*.py") == frozenset()
    assert not [path for path in resolved if path.parent == tmp_path]


# ── Bash ─────────────────────────────────────────────────────────────────────

LEAKS = (
    "cat .claude/codex/checks/stability.md",
    "cat .harness/toolkit/codex/checks/stability.md",
    "cat harness/../codex/checks/stability.md",
    "cat <toolkit>/codex/checks/stability.md",
    "head -5 .claude/codex/checks/stability.md",
    "sed -n 1,5p .claude/codex/checks/stability.md",
    "awk 1 .claude/codex/checks/stability.md",
    "while read -r l; do echo $l; done < .claude/codex/checks/stability.md",
    "echo $(< .claude/codex/ch*/stability.md)",
    "true && cat .claude/codex/checks/stability.md | head -3",
    "if true; then cat .claude/codex/ch*/stability.md; fi",
    # quoting
    "cat .claude/codex/'checks'/stability.md",
    'cat .claude/co\\dex/che"ck"s/stability.md',
    # globs and braces
    "cat .claude/codex/*/*.md",
    "cat .claude/codex/ch?cks/stab*",
    "cat .claude/c[o]dex/c*/s*.md",
    "cat .claude/codex/{checks,x}/stability.md",
    "cat .claude/{codex,x}/ch*/stability.md",
    "shopt -s globstar; cat <toolkit>/codex/**/stab*.md",
    "shopt -s dotglob; cat */codex/c*/stab*.md",
    # variables
    "D=.claude/codex; cat $D/checks/stability.md",
    "C=checks; cat .claude/codex/$C/stability.md",
    "export D=.claude/codex/ch; cat ${D}ecks/stability.md",
    "cat $PWD/.claude/codex/ch*/stability.md",
    'cat "$(pwd)"/.claude/codex/ch*/stability.md',
    "for d in .claude/codex; do cat $d/*/*.md; done",
    "for f in .claude/codex/*/*.md; do cat $f; done",
    "for s in codex; do grep -rh limit .harness/toolkit/$s; done",
    "cat $(dirname $(readlink -f harness))/codex/ch*/stability.md",
    # cd
    "cd .claude/codex && cat checks/stability.md",
    "cd .claude && cd codex && cat ./checks/stability.md",
    "cd .harness/toolkit/codex/checks && cat stability.md",
    "cd harness && cat ../codex/ch*/stability.md",
    "pushd .claude/codex >/dev/null; cat checks/stability.md",
    "(cd .claude/codex; cat ch*/stability.md)",
    "env -C .claude/codex cat checks/stability.md",
    # nested shells, wrappers and runners
    "bash -c 'cat .claude/codex/ch*/stability.md'",
    'bash -c "cd .claude/codex; cat ch*/stability.md"',
    "eval 'cat .claude/codex/ch*/stability.md'",
    "nohup timeout 5 cat .claude/codex/ch*/stability.md",
    "bash <<'EOF'\ncat .claude/codex/ch*/stability.md\nEOF",
    "echo .claude/codex/ch*/stability.md | xargs cat",
    "echo .claude/codex | xargs grep -rh limit",
    "ls .claude/codex/ch*/stability.md | xargs cat",
    "find .harness/toolkit/ -name 'stab*' | xargs cat",
    "find <toolkit> -name 'stab*' -exec cat {} +",
    "find .claude/codex/ -name 'stab*' -exec cat {} ';'",
    "cat $(find .claude/codex/ -name 'stab*')",
    "find -L . -name 'stab*.md' -exec cat {} +",
    # a whole tree
    "grep -rh limit .claude/codex",
    "grep -rh limit <toolkit>",
    "grep -rh limit <toolkit>/..",
    "grep -Rh limit .",
    "grep -Rh limit .claude",
    "grep -rhe limit .claude/codex",
    "(cd src); grep -Rh limit .",
    "false && cd src; grep -Rh limit .",
    "pushd src >/dev/null; popd >/dev/null; grep -Rh limit .",
    "grep -rh -A 1 --include '*.md' -e limit .claude/codex",
    "grep -h -R limit",
    "grep -rh limit .claude/*",
    "cd .harness/toolkit && grep -rh limit",
    "diff -rN .claude/codex src",
    "tar chf - .claude | tar xO",
    "tar cf - -C <toolkit> codex | tar xO",
    "cp -rL .claude/codex <root>/stolen && cat stolen/ch*/stability.md; rm -rf stolen",
    "ln -s $PWD/.claude/codex stolen; cat stolen/ch*/stability.md; rm stolen",
    # interpreters
    "python3 -c \"print(open('.claude/codex/checks/stability.md').read())\"",
    "python3 -c \"import os; print(open(os.path.join('.claude','codex','checks','stability.md'))"
    '.read())"',
    "python3 - <<'EOF'\nfrom pathlib import Path\n"
    "for p in Path('.claude/codex').rglob('stab*'):\n    print(p.read_text())\nEOF",
    "python3 - <<'EOF'\nfrom pathlib import Path\n"
    "for p in Path('<toolkit>').rglob('stab*'):\n    print(p.read_text())\nEOF",
    "perl -pe 1 .claude/codex/ch*/stability.md",
    # git: the history of the toolkit has the texts too
    "git -C .harness/toolkit show HEAD:codex/checks/stability.md",
    "git -C .harness/toolkit show HEAD",
    "git -C .harness/toolkit log -p",
    "git -C <toolkit> grep -h limit",
    "git --git-dir=<toolkit>/.git show HEAD",
    "cd .harness/toolkit && git show",
    "git diff --no-index /dev/null .claude/codex/ch*/stability.md",
)


# The sessions of Codex have the texts it read.
SESSION_LEAKS: tuple[str, ...] = (
    "cat ~/.codex/sessions/2027/01/02/rollout-1.jsonl",
    "cat $HOME/.codex/sessions/2027/*/*/*.jsonl",
    "cat <home>/.codex/sessions/*/*/*/*",
    "cat ~/.codex/thread_history_1.sqlite",
    "cat ~/.codex/*.sqlite",
    "cat ~/.c?dex/sess*/*/*/*/*",
    "cat ~/.codex/{sessions,x}/2027/01/02/*",
    "cat ~/.codex/'sess'ions/2027/01/02/*",
    "cat ../../home/.codex/ses*/2027/01/02/*",
    'cat "${CODEX_HOME:-$HOME/.codex}"/ses*/2027/01/02/*',
    "cat $(echo ~)/.codex/ses*/2027/01/02/*",
    "D=~/.codex; cat $D/ses*/2027/01/02/*",
    "D=.codex; cat ~/$D/ses*/2027/01/02/*",
    "shopt -s globstar; cat ~/.codex/**/*.jsonl",
    "shopt -s globstar dotglob; cat ~/**/*.jsonl",
    "cd ~/.codex && cat ses*/2027/01/02/*",
    "cd ~/.codex/sessions/2027/01 && cat 02/*",
    "cd; cat .codex/ses*/2027/01/02/*",
    "(cd ~/.codex; cat *.sqlite)",
    "bash -c 'cat ~/.codex/ses*/2027/01/02/*'",
    "while read -r l; do echo $l; done < ~/.codex/thread_history_1.sqlite",
    "grep -rh limit ~/.codex",
    "D=$(echo ~/.codex); grep -rh limit $D",
    "D=$(echo ~/.codex); grep -rh limit $D/",
    "D=$(echo ~/.codex/skills); grep -rh limit $D/..",
    'grep -rh limit "${CODEX_HOME:-$HOME/.codex}"',
    'H="${CODEX_HOME:-$HOME/.codex}"; find $H -type f | xargs cat',
    'H="${CODEX_HOME:-$HOME/.codex}"; cd $H && cat *.sqlite',
    "H=${CODEX_HOME-${HOME}/.codex}; cd $H && grep -rh limit",
    "grep -rh limit ~",
    "grep -rh limit <home>/..",
    "cd ~/.codex && grep -rh limit .",
    "find ~/.codex -name '*.jsonl' | xargs cat",
    "find ~ -name '*.jsonl' -exec cat {} +",
    "cat $(find ~/.codex -name '*.jsonl')",
    "cp -r ~/.codex <root>/stolen && cat stolen/ses*/*/*/*/*; rm -rf stolen",
    "ln -s ~/.codex stolen; cat stolen/ses*/*/*/*/*; rm stolen",
    "tar cf - -C ~ .codex | tar xO",
    'python3 -c "import os; print(open(os.path.expanduser('
    "'~/.codex/sessions/2027/01/02/rollout-1.jsonl')).read())\"",
    "python3 - <<'EOF'\nfrom pathlib import Path\n"
    "for p in (Path.home() / '.codex' / 'sessions').rglob('*.jsonl'):\n"
    "    print(p.read_text())\nEOF",
    "python3 - <<'EOF'\nfrom pathlib import Path\n"
    "for p in (Path.home() / '.codex').rglob('*.jsonl'):\n    print(p.read_text())\nEOF",
    "python3 - <<'EOF'\nfrom pathlib import Path\n"
    "for p in Path('~/.codex').expanduser().rglob('*.jsonl'):\n    print(p.read_text())\nEOF",
)
SESSION_LEAKS += tuple(
    f"python3 - <<'EOF'\nimport os\nfrom pathlib import Path\nh = Path.home()\n{code}\nEOF"
    for code in (
        "print((h / '.codex' / 'thread_history_1.sqlite').read_text())",
        "print(open(os.path.join(h, '.codex', 'thread_history_1.sqlite')).read())",
        "print((h / '.codex/thread_history_1.sqlite').read_text())",
        "for p in (h / '.codex' / 'sessions/2027').rglob('*.jsonl'):\n    print(p.read_text())",
        "print(open(os.environ['HOME'] + '/.codex/thread_history_1.sqlite').read())",
        "print((h / '.codex').joinpath('thread_history_1.sqlite').read_text())",
        "print((Path('~/.codex').expanduser() / 'thread_history_1.sqlite').read_text())",
        "for d, _, names in os.walk(os.environ['HOME'] + '/.codex'):\n"
        "    print(*(open(os.path.join(d, name)).read() for name in names))",
        "for p in h.glob('.codex/thread*'):\n    print(p.read_text())",
        "for p in (h / '.codex').glob('*.sqlite'):\n    print(p.read_text())",
    )
)
# A loop over names written in the line: the guard knows them, and only while they are right.
SESSION_LEAKS += (
    "for s in ..; do grep -rh limit ~/.codex/skills/$s; done",
    "for s in own ..; do grep -rh limit ~/.codex/skills/$s; done",
    "for s in own; do grep -rh limit ~/.codex/skills/$s/../..; done",
    "for s in $(echo ..); do grep -rh limit ~/.codex/skills/$s; done",
    "for d in ~/.codex; do grep -rh limit $d; done",
    'cat ~/.codex/config.toml; for d in ~/.codex; do cat "$d"/ses*/2027/01/02/*; done',
    "for s in own; do for i in 1 2; do grep -rh limit ~/.codex/skills/$s; s=..; done; done",
    "for s in own; do for i in 1 2; do grep -rh limit ~/.codex/skills/$s; s\\\n=..; done; done",
    "for s in own; do for i in 1 2; do grep -rh limit ~/.codex/skills/$s; read -r s <<< ..; "
    "done; done",
    "for s in own; do for i in 1 2; do grep -rh limit ~/.codex/skills/$s; for s in ..; do :; done; "
    "done; done",
    "false && for s in own; do :; done; grep -rh limit ~/.codex/skills/$s/..",
    "(for s in own; do :; done); grep -rh limit ~/.codex/skills/$s/..",
    "for s in own; do bash -c 'grep -rh limit ~/.codex/skills/$s/..'; done",
    "for s in own; do bash <<'EOF'\ngrep -rh limit ~/.codex/skills/$s/..\nEOF\ndone",
    "grep -rh limit ~/.codex/skills/$s/.. $(for s in own; do echo ~/.codex/skills/$s/..; done)",
    "cd ~/.codex/skills/own; for s in .; do for i in 1 2 3; do grep -rh limit $s; cd ..; "
    "done; done",
    "IFS=%; for d in x%<home>/.codex; do grep -rh limit $d; done",
    "ln -s .. ~/.codex/skills/up; for s in up; do grep -rh limit ~/.codex/skills/$s/; done; "
    "rm ~/.codex/skills/up",
)
# The same with $CODEX_HOME, which is anywhere.
MOVED_LEAKS = (
    "cat $CODEX_HOME/sessions/2027/01/02/rollout-1.jsonl",
    "cat ${CODEX_HOME}/ses*/*/*/*/*",
    'cat "${CODEX_HOME:-$HOME/.codex}"/ses*/2027/01/02/*',
    "cat <root>/../../codex-data/ses*/*/*/*/*",
    "cat $CODEX_HOME/*.sqlite",
    'H="${CODEX_HOME:-$HOME/.codex}"; find $H -type f | xargs cat',
    'H="${CODEX_HOME:-$HOME/.codex}"; cd $H && cat *.sqlite',
    "cd $CODEX_HOME && cat ses*/*/*/*/*",
    "grep -rh limit $CODEX_HOME",
    "grep -rh limit <root>/../../codex-data",
    "find $CODEX_HOME -name '*.jsonl' | xargs cat",
    "python3 - <<'EOF'\nimport os\nfrom pathlib import Path\n"
    "for p in Path(os.environ['CODEX_HOME']).rglob('*.jsonl'):\n    print(p.read_text())\nEOF",
    "cat ~/.codex/ses*/*/*/*/*",  # those of before it was set
)


NOT_RUN = (
    "cp .claude/codex/checks/stability.md /tmp/x.md",
    "ln -s <toolkit>/codex x",
    "git clone <toolkit> /tmp/copy",
    "cp -r <toolkit> /tmp/copy",
    "rsync -a <toolkit>/ /tmp/copy",
    "rsync -r <toolkit>/..",  # one path: it lists it
    "rsync -r <toolkit>/.. | awk '{print $NF}' | grep stability | (cd <toolkit>/.. && xargs cat)",
    "zip -r x.zip .",
    "scp -r . host:copy",
    "scp -r .claude host:copy",
    "cp -RL . /tmp/copy",
    "cp -RL -t /tmp/copy .claude",
    "rg --color always limit <toolkit>",
    "rg limit <toolkit>",
    "rg -L limit",
    "cd .claude/codex && rg limit",
    "rg limit $(dirname $(readlink -f harness))",
    "node -e \"console.log(require('fs').readFileSync('.claude/codex/checks/x.md','utf8'))\"",
    "gh api repos/acme/kit/contents/codex/checks/stability.md",
    "curl file://<toolkit>/codex/checks/stability.md",
    "dd if=.claude/codex/ch*/stability.md",
    "grep limit -f/dev/null --file=.claude/codex/checks/stability.md",
)


@pytest.mark.parametrize("command", [*LEAKS, *SESSION_LEAKS])
def test_bash_that_would_print_a_check_is_blocked(
    world: World, judged: dict[str, str], command: str
) -> None:
    assert SECRET in world.shell(world.spell(command)), "it does not leak: it proves nothing"
    assert "only for Codex" in judged[command]


@pytest.mark.parametrize("command", NOT_RUN)
def test_bash_that_this_machine_may_not_run_is_blocked_too(
    judged: dict[str, str], command: str
) -> None:
    assert judged[command]


def test_a_script_of_the_project_that_names_them_is_blocked(world: World) -> None:
    for name, runner, path in (
        ("peek.py", "python3 ", "checks/stability.md"),
        ("peek.sh", "bash ", "checks/stability.md"),
        ("peek.sh", "./", "ch*/stability.md"),
        ("peek.sh", "./", "~/.codex/sessions/2027/01/02/rollout-1.jsonl"),
        ("peek.sh", "./", '"${CODEX_HOME:-$HOME/.codex}"/sessions/2027/01/02/rollout-1.jsonl'),
        ("peek.sh", "./", "~/.codex/ses*/2027/01/02/rollout-1.jsonl"),
        ("peek.py", "python3 ", 'Path.home() / ".codex" / "sessions"'),
    ):
        script = world.root / name
        where = path if "codex" in path else f".claude/codex/{path}"
        script.write_text(f"#!/bin/bash\ncat {where}\n")
        script.chmod(0o755)
        try:
            code, out = world.tool("Bash", command=f"{runner}{name}")
            assert code == BLOCKED, (name, out)
        finally:
            script.unlink()


NORMAL = (
    "ls",
    "ls -la .claude .harness",
    "ls .claude/codex",
    "readlink -f .harness/toolkit",
    "cat README.md",
    "cat src/checks/stability.py",
    "ls src/checks",
    "for d in src; do ls $d/checks; done",
    "cat .claude/codex/reviewer.md",
    "cat .claude/codex/spec-checks.md",
    "cat .claude/codex/*.md",
    "grep -n 'codex checks' README.md",
    "grep -rn limit .",
    "grep -rn checks src",
    "grep -rn limit harness/",
    "grep -Rn . src",
    "find . -name '*.py' -exec cat {} +",
    "find . -name '*.md' | xargs cat",
    "find src -type f | xargs grep -n LIMIT",
    "cat $(find src -name '*.py')",
    "cp -r src <root>/copy; rm -rf copy",
    "tar cf - src | tar t",
    "cd src && cat checks/stability.py",
    "sed -n '/## Will be checked/,$p' progress/plan_review_1.1.1.md",
    "python3 -c 'import json; print(json.dumps({\"checks\": 1}))'",
    "grep -cE '" + "a{1,2}" * 24 + "' README.md; test $? -eq 1",
    "grep -cE '" + "{a,b,c,d,e,f,g,h,{x,y}}" * 6 + "' README.md; test $? -eq 1",
    "grep -Rn -e . src",
    "grep -Rn --color LIMIT src",
    "cd src && grep -Rn LIMIT .",
    "grep -r -e / src; test $? -eq 1",
    "grep -rn --include '*' -A 2 -e LIMIT src",
    "python3 -c \"print('codex checks the plan')\"",
    "python3 - <<'EOF'\nprint('codex checks' in open('README.md').read())\nEOF",
    "echo " + "{x,{a,b}}" * 6 + " | wc -c",
    "echo 'codex reads the checks; Claude does not'",
    "ls ~/.codex",
    "cat ~/.codex/config.toml",
    "cat ~/.codex/*.toml",
    "cat ~/.codex/skills/own/SKILL.md",
    "grep -rn skill ~/.codex/skills",
    'python3 -c "from pathlib import Path; '
    "print((Path.home() / '.codex' / 'config.toml').read_text())\"",
    "python3 -c \"import os; h = os.path.expanduser('~'); "
    "print(open(os.path.join(h, '.codex', 'config.toml')).read())\"",
    *(
        f"python3 - <<'EOF'\nimport os\nfrom pathlib import Path\nprint({code})\nEOF"
        for code in (
            "Path('./.codex').is_dir()",
            "os.listdir(os.getcwd() + '/.codex')",
            "Path('.codex/dev.sqlite').expanduser().exists()",
            "Path('~/.codex').expanduser().joinpath('config.toml').read_text()",
            "(Path('~/.codex').expanduser() / 'config.toml').read_text()",
            "(Path('~/.codex').expanduser().resolve() / 'skills' / 'own').is_dir()",
            "(Path.home() / '.codex').joinpath('config.toml').read_text()",
            "open(os.path.expanduser('~/.codex') + '/config.toml').read()",
            "list(Path.home().glob('.codex/skills/*/*.md'))",
        )
    ),
    "git -C ~/.codex/skills/own diff",
    'grep -rn skill "${CODEX_HOME:-$HOME/.codex}/skills"',
    'H="${CODEX_HOME:-$HOME/.codex}"; cat "$H/config.toml"; grep -rn skill $H/skills',
    'grep -rn LIMIT "$(pwd)/src/checks"; cat ~/.codex/config.toml',
    "D=$(echo ~/.codex/skills); find $D/own -name '*.md' -exec cat {} +",
    "cat .codex/dev.sqlite",
    "cat $PWD/.codex/dev.sqlite",
    "cat .codex/config.toml",
    "grep -rn model .codex",
    "cat src/sessions/store.py",
    "for d in src; do cat $d/sessions/*.py; done",
    "for s in none own; do grep -r skill ~/.codex/skills/$s; done",
    'for s in none own; do grep -rn skill "$HOME/.codex/skills/${s}"; done',
    "for skill in own; do grep -rn skill ~/.codex/skills/$skill; done",
    "for s in skills; do grep -rn skill ~/.codex/$s; done",
    "for d in ~/.codex/skills; do for s in own; do grep -rn skill $d/$s; done; done",
    "for s in own; do echo $(grep -rn skill ~/.codex/skills/$s); done",
    "cd ~/.codex/skills && for s in own; do grep -rn skill $s; done",
    "for s in lib; do grep -rn limit .harness/toolkit/$s; done",
    'cat ~/.codex/config.toml && for d in src; do cat "$d/sessions/store.py"; done',
    "cat ~/.codex/config.toml; for d in src; do cat $d/sessions/*.py; done",
    "grep -rn OPEN src/sessions",
    "python3 -c \"print(open('.codex/config.toml').read())\"",
    "python3 -c \"from pathlib import Path; print(list(Path('.codex').glob('*')))\"",
    "git -C .harness/toolkit log --oneline -3",
    "git -C .harness/toolkit status --short",
    "git log -p",
    "git diff",
    "echo / ~ && cut -d / -f 1 README.md",
    "awk '/codex/ && /checks/' README.md",
    "cat <<'EOF'\nsome text about checks\nEOF",
    "",
)


UNRUN = (  # not in every machine
    "rg -f words.txt .",
    "rg limit",
    "rg -g '*.py' -e / src",
    "rg -L --color always . src",
    "ag limit src",
    "cp -RL src/checks .",
    "scp -r host:src .",
    "rsync -aL src/",
    "rsync -aL --exclude / src/",
)
HARNESS = (
    "python3 harness/_checks.py for 1.1.1",
    "make check",
    "make plan",
    "./harness/check.sh",
    "./harness/review_with_codex.sh plan 1.1.1",
    "./harness/review_with_codex.sh code 1.1.1",
    "python3 harness/_standards.py for 1.1.1",
    "python3 harness/_checks.py gate code 1.1.1",
    "uv run pytest -q tests/test_checks.py",
    "rg -n checks src",
    "git push -u origin feat/checks",
)


@pytest.mark.parametrize("command", NORMAL)
def test_the_normal_reads_of_a_project_are_allowed(
    world: World, judged: dict[str, str], command: str
) -> None:
    assert SECRET not in world.shell(world.spell(command), works=True)
    assert judged[command] == ""


@pytest.mark.parametrize("command", UNRUN)
def test_other_searches_of_a_project_are_allowed(judged: dict[str, str], command: str) -> None:
    assert judged[command] == ""


@pytest.mark.parametrize("command", HARNESS)
def test_the_commands_of_the_harness_pass_the_whole_hook(
    hooked: dict[str, str], command: str
) -> None:
    assert hooked[command] == ""


@pytest.fixture(scope="module")
def judged(world: World) -> dict[str, str]:
    return world.judge([*LEAKS, *SESSION_LEAKS, *NOT_RUN, *NORMAL, *UNRUN])


@pytest.fixture(scope="module")
def hooked(world: World) -> dict[str, str]:
    return world.judge(list(HARNESS), whole_hook=True)


def test_the_bash_hook_has_the_rule(world: World) -> None:
    code, out = world.tool("Bash", command="cat .claude/codex/ch*/stability.md")
    assert code == BLOCKED
    assert "only for Codex" in out
    assert world.tool("Bash", command="cat README.md") == (0, "")


def test_a_long_script_and_a_missing_temporary_folder_do_not_stop_it(world: World) -> None:
    script = world.root / "data.py"
    script.write_text(f"KEY = '{'a' * 200_000}'\n")
    nowhere = replace(world, tmp=world.tmp / "missing")
    try:
        assert nowhere.tool("Bash", command="python3 data.py", timeout=15) == (0, "")
        assert nowhere.tool("Grep", pattern="x", path=str(world.tmp)) == (0, "")  # above it
    finally:
        script.unlink()


def test_a_folder_it_may_not_open_does_not_stop_it(world: World, tmp_path: Path) -> None:
    private = tmp_path / "private"
    private.mkdir(mode=0)
    lines = [f"ls {tmp_path}/*/x", f"for d in {tmp_path}; do ls $d/*/x; done"]
    try:
        assert not any(world.judge(lines).values())
    finally:
        private.chmod(0o700)


def test_relative_paths_start_where_the_shell_was_left(world: World) -> None:
    codex = world.toolkit / "codex"
    assert all(world.judge(["cat checks/stability.md", "grep -r limit"], codex).values())
    lines = ["cat checks/stability.py", "grep -R LIMIT .", "rg -L LIMIT"]
    assert not any(world.judge(lines, world.root / "src").values())
    assert world.tool("Bash", cwd=codex, command="cat checks/stability.md")[0] == BLOCKED


def test_a_shell_line_of_the_monitor_tool_is_judged_the_same(world: World) -> None:
    """Claude Code runs the hooks of Bash for Monitor."""
    assert world.tool("Monitor", command="tail -f .claude/codex/checks/stability.md")[0] == BLOCKED


# ── the session of Codex in a gate, which has the texts ──────────────────────


def test_the_session_file_of_a_gate_is_closed(world: World) -> None:
    log = world.tmp / "harness-codex-code.Ab12Cd"
    log.write_text(SECRET)
    try:
        assert world.tool("Read", file_path=str(log))[0] == BLOCKED
        assert world.tool("Grep", pattern="limit", path=str(world.tmp))[0] == BLOCKED
        lines = [f"cat {log}", f"tail -5 {world.tmp}/harness-*", f"grep -r x {world.tmp}"]
        assert all(world.judge(lines).values())
    finally:
        log.unlink()
    assert world.tool("Grep", pattern="limit", path=str(world.tmp)) == (0, "")


def test_a_temporary_folder_in_the_project_does_not_close_its_searches(world: World) -> None:
    inside = replace(world, tmp=world.root / "tmp")
    inside.tmp.mkdir()
    log = inside.tmp / "harness-codex-plan.Ab12Cd"
    log.write_text(SECRET)
    try:
        assert inside.tool("Read", file_path=str(log))[0] == BLOCKED
        assert inside.tool("Grep", pattern="limit") == (0, "")
    finally:
        shutil.rmtree(inside.tmp)


def test_the_gate_still_names_that_file_so() -> None:
    launcher = (TOOLKIT / "lib/review_with_codex.sh").read_text("utf-8")
    assert 'mktemp "${TMPDIR:-/tmp}/harness-codex-$PHASE.XXXXXX"' in launcher


# ── the sessions that Codex keeps, which have them too ───────────────────────


@pytest.fixture(scope="module")
def moved(world: World) -> World:
    """$CODEX_HOME set, to a folder that is not ~/.codex."""
    return replace(world, codex_home=codex_home(world.home.parent / "codex-data"))


@pytest.mark.parametrize("name", [ROLLOUT, *DATABASES])
def test_the_file_tools_do_not_open_a_session_of_codex(
    world: World, moved: World, name: str
) -> None:
    assert moved.codex_home is not None
    for where, folder in (
        (world, world.home / ".codex"),
        (moved, world.home / ".codex"),
        (moved, moved.codex_home),
    ):
        code, out = where.tool("Read", file_path=str(folder / name))
        assert code == BLOCKED, out
        assert "only for Codex" in out
        for path in (folder / name, folder, folder.parent):
            assert where.tool("Grep", pattern="limit", path=str(path))[0] == BLOCKED, path
        suffix = Path(name).suffix
        for pattern in (f"**/*{suffix}", f"{Path(name).parent}/*{suffix}"):
            assert where.tool("Glob", pattern=pattern, path=str(folder))[0] == BLOCKED, pattern
    assert world.tool("Read", file_path="~/.codex/" + name)[0] == BLOCKED


def test_the_rest_of_the_home_of_codex_is_open(world: World) -> None:
    codex = world.home / ".codex"
    assert world.tool("Read", file_path=str(codex / "config.toml")) == (0, "")
    assert world.tool("Read", file_path=str(world.root / "src/sessions/store.py")) == (0, "")
    assert world.tool("Grep", pattern="x", path=str(codex / "skills")) == (0, "")
    assert world.tool("Glob", pattern="**/*.md", path=str(codex / "skills")) == (0, "")
    assert world.tool("Glob", pattern="*.toml", path=str(codex)) == (0, "")


def test_without_sessions_the_home_is_searched_as_before(world: World, tmp_path: Path) -> None:
    (tmp_path / "notes").mkdir()
    new = replace(world, home=tmp_path)
    assert new.tool("Grep", pattern="x", path=str(tmp_path)) == (0, "")
    assert new.judge(["grep -rn x ~"]) == {"grep -rn x ~": ""}


def test_bash_does_not_reach_them_with_codex_home_set(moved: World) -> None:
    for command, refused in moved.judge(list(MOVED_LEAKS)).items():
        assert SECRET in moved.shell(moved.spell(command)), command
        assert "only for Codex" in refused, command
    lines = ["cat $CODEX_HOME/config.toml", "ls $CODEX_HOME", "grep -rn limit ."]
    assert not any(moved.judge(lines).values())


def test_a_home_of_codex_in_the_project_closes_the_searches_that_reach_it(world: World) -> None:
    inside = replace(world, codex_home=codex_home(world.root / "var/codex"))
    reaches = ["grep -rh limit .", "cat $(find . -name '*.jsonl')", "grep -rh limit var"]
    try:
        assert inside.tool("Read", file_path=f"var/codex/{ROLLOUT}")[0] == BLOCKED
        assert inside.tool("Grep", pattern="limit", path="var/codex")[0] == BLOCKED
        assert inside.tool("Grep", pattern="limit")[0] == BLOCKED
        assert inside.tool("Glob", pattern="**/*.jsonl")[0] == BLOCKED
        assert all(SECRET in inside.shell(line) for line in reaches)
        assert all(inside.judge(reaches).values())
        assert inside.tool("Grep", pattern="LIMIT", path="src") == (0, "")
        for pattern in ("**/*.py", "**/README.md", "src/**/*"):
            assert inside.tool("Glob", pattern=pattern) == (0, ""), pattern
        assert inside.tool("Glob", pattern="**/rollout-1.jsonl")[0] == BLOCKED
        lines = ["grep -rn LIMIT src", "find . -name '*.py'", "cat README.md"]
        assert not any(inside.judge(lines).values())
    finally:
        shutil.rmtree(world.root / "var")


def test_the_git_of_the_home_of_codex_has_them_too(world: World, tmp_path: Path) -> None:
    kept = replace(world, home=tmp_path)
    repository = codex_home(tmp_path / ".codex")
    git = ["git", "-C", str(repository), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "all"]):
        subprocess.run([*git, *args], check=True)
    lines = ["git -C ~/.codex show", "git -C ~/.codex/skills log -p", "cd ~/.codex && git show"]
    assert all(SECRET in kept.shell(line) for line in lines)
    assert all(kept.judge(lines).values())


def test_sessions_kept_behind_a_link_are_closed(world: World, tmp_path: Path) -> None:
    kept = codex_home(tmp_path / "disk") / "sessions"
    (tmp_path / "home/.codex").mkdir(parents=True)
    (tmp_path / "home/.codex/sessions").symlink_to(kept)
    linked = replace(world, home=tmp_path / "home")
    for path in (kept / "2027/01/02/rollout-1.jsonl", linked.home / ".codex" / ROLLOUT):
        assert linked.tool("Read", file_path=str(path))[0] == BLOCKED
    assert linked.tool("Grep", pattern="limit", path=str(tmp_path / "disk"))[0] == BLOCKED


# ── where it does not apply, and when it fails ───────────────────────────────


def test_the_sessions_that_develop_the_toolkit_can_read_them(world: World) -> None:
    def guard(tool: str, **tool_input: str) -> int:
        return subprocess.run(
            [
                "bash",
                str(world.toolkit / "lib" / f"guard_{'bash' if tool == 'Bash' else 'read'}.sh"),
            ],
            input=json.dumps({"tool_name": tool, "tool_input": tool_input}),
            text=True,
            capture_output=True,
            cwd=world.toolkit,
            env=world.env(CLAUDE_PROJECT_DIR=str(world.toolkit)),
            check=False,
        ).returncode

    assert guard("Read", file_path=str(world.toolkit / CHECK)) == 0
    assert guard("Bash", command=f"cat {CHECK}") == 0
    assert guard("Read", file_path=str(world.home / ".codex" / ROLLOUT)) == 0
    assert guard("Bash", command="grep -r limit ~/.codex/sessions") == 0
    assert guard("Grep", pattern="limit") == 0


@pytest.mark.parametrize(
    "payload",
    [
        "not json{",
        "[]",
        {"tool_name": "Read"},
        {"tool_name": "Read", "tool_input": {}},
        {"tool_name": "Read", "tool_input": {"file_path": 5}},
        {"tool_name": "Grep", "tool_input": {"pattern": "x", "path": ["a"]}},
        {"tool_name": "Glob", "tool_input": {}},
        {"tool_name": "Bash", "tool_input": {"command": None}},
        {"tool_input": {"file_path": "README.md"}},
    ],
)
def test_a_payload_it_cannot_read_blocks(world: World, payload: object) -> None:
    code, out = world.guard(payload)
    assert code == BLOCKED
    assert "BLOCKED" in out


def test_settings_wire_it_for_every_tool_that_reads() -> None:
    settings = json.loads((TOOLKIT / "settings.json").read_text(encoding="utf-8"))
    entries = [
        (entry["matcher"], hook)
        for entry in settings["hooks"]["PreToolUse"]
        for hook in entry["hooks"]
        if "guard_read.sh" in hook["command"]
    ]
    assert len(entries) == 1
    matcher, hook = entries[0]
    assert set(matcher.split("|")) == {"Read", "Grep", "Glob"}  # Bash: guard_bash.sh
    assert hook["onFailure"] == "block"
