"""Issue #137: harness/WORKFLOW.md always reaches the session.

Claude Code drops, without a word, an import whose file resolves outside the project, and
harness/ is a link to the toolkit. So each clone keeps a real copy, .harness/WORKFLOW.md
(out of git), imported by CLAUDE.md and kept equal to the toolkit's by the SessionStart
hook, install.sh and make harness-link. A project that has not migrated changes nothing.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import TOOLKIT, Project, bash_payload, human_env, write_payload

sys.path.insert(0, str(TOOLKIT / "lib"))
import _parallel
import _parallel_launch
import _upgrade as _upgrade_module
import _workflow

UPGRADE = TOOLKIT / "lib/_upgrade.py"
HOOK = "workflow_sync.sh"
SOURCE = TOOLKIT / "lib/WORKFLOW.md"
COPY = ".harness/WORKFLOW.md"
NEW, OLD = "@.harness/WORKFLOW.md", "@harness/WORKFLOW.md"
TEMPLATES = ("templates", "templates-c")
LINKS = {
    ".claude/agents": "../.harness/toolkit/agents",
    ".claude/codex": "../.harness/toolkit/codex",
    ".claude/skills": "../.harness/toolkit/skills",
    ".claude/settings.json": "../.harness/toolkit/settings.json",
    "harness": ".harness/toolkit/lib",
}
IDENTITY = {
    f"GIT_{who}_{what}": value
    for who in ("AUTHOR", "COMMITTER")
    for what, value in (("NAME", "dev"), ("EMAIL", "dev@example.com"))
}


# ── helpers ──────────────────────────────────────────────────────────────────


def _env(tmp_path: Path) -> dict[str, str]:
    cfg = tmp_path / "empty.gitconfig"
    cfg.touch()
    base = {k: v for k, v in human_env().items() if not k.startswith(("GIT_", "HARNESS_"))}
    return {
        **base,
        **IDENTITY,
        "GIT_CONFIG_GLOBAL": str(cfg),
        "GIT_CONFIG_NOSYSTEM": "1",
        "CLAUDE_HOME": str(tmp_path / "claude-home"),
    }


def _run(root: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=root,
        env=_env(root.parent),
        text=True,
        capture_output=True,
        check=False,
        stdin=subprocess.DEVNULL,
    )


def _git(root: Path, *args: str) -> str:
    res = _run(root, "git", *args)
    assert res.returncode == 0, res.stderr
    return res.stdout


def _status(root: Path) -> str:
    return _git(root, "status", "--porcelain", "-uall")


def _repo(tmp_path: Path, claude: str, tset: str = "templates") -> Path:
    """An installed project, committed, with portable links and that CLAUDE.md."""
    root = tmp_path / "proj"
    (root / ".harness").mkdir(parents=True)
    (root / ".claude").mkdir()
    for rel, target in LINKS.items():
        (root / rel).symlink_to(target)
    (root / ".harness/toolkit").symlink_to(TOOLKIT)
    (root / "Makefile").write_text((TOOLKIT / tset / "Makefile").read_text())
    (root / "AGENTS.md").write_text((TOOLKIT / tset / "AGENTS.md").read_text())
    readme = root / "docs/plan/issues/README.md"
    readme.parent.mkdir(parents=True)
    readme.write_text((TOOLKIT / tset / "docs/plan/issues/README.md").read_text())
    (root / "CLAUDE.md").write_text(claude)
    (root / ".gitignore").write_text(".harness/toolkit\n.harness/migrations/\n")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "root")
    return root


def _template(tset: str, line: str) -> str:
    """That set's CLAUDE.md with <line> as its import."""
    text = (TOOLKIT / tset / "CLAUDE.md").read_text()
    return text.replace(f"\n{NEW}\n", f"\n{line}\n")


def _hook(root: Path) -> subprocess.CompletedProcess[str]:
    env = {**_env(root.parent), "CLAUDE_PROJECT_DIR": str(root), "CLAUDECODE": "1"}
    return subprocess.run(
        ["bash", str(root / "harness" / HOOK)],
        cwd=root,
        env=env,
        input=json.dumps({"hook_event_name": "SessionStart", "source": "startup"}),
        text=True,
        capture_output=True,
        check=False,
    )


def _level(root: Path) -> list[str]:
    """What `make check` says about the workflow (section 8), line by line."""
    res = _run(root, sys.executable, str(UPGRADE), "level", str(root))
    assert res.returncode == 0, res.stdout + res.stderr  # never red
    return [line for line in res.stdout.splitlines() if "WORKFLOW.md" in line]


def _tree(root: Path) -> dict[str, tuple[str, int]]:
    """Every entry but git's: content or target, and mtime."""
    found = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if rel.parts[0] == ".git" or path.is_dir() and not path.is_symlink():
            continue
        what = os.readlink(path) if path.is_symlink() else path.read_text()
        found[rel.as_posix()] = (what, path.lstat().st_mtime_ns)
    return found


# ── what CLAUDE.md imports ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "imported"),
    [
        (f"# P\n\n{NEW}\n", True),
        (f"{NEW}", True),
        (f"The rules: {NEW} apply.\n", True),
        (f"{OLD}\n", False),
        ("", False),
        (f"{NEW}.bak\n", False),
        (f"mail{NEW}\n", False),
        (f"`{NEW}`\n", False),
        (f"``a ` {NEW}``\n", False),
        (f"```\n{NEW}\n```\n", False),
        (f"~~~md\n```\n{NEW}\n~~~\n", False),
        (f"````\n```\n{NEW}\n````\n", False),
        (f"```\ncode\n```\n{NEW}\n", True),
        (f"<!-- off\n{NEW}\n-->\n", False),
        (f"<!-- off -->\n{NEW}\n", True),
        # Indented, as Claude Code 2.1.358 was seen to read it:
        (f"# P\n\n    {NEW}\n", False),
        (f"# P\n\n\t{NEW}\n", False),
        (f"# P\n\n    code\n\n    {NEW}\n", False),
        (f"# P\n\n- item\n\n    {NEW}\n", True),
        (f"# P\n\ntext\n    {NEW}\n", True),
        (f"- item\n\ntext\n\n    {NEW}\n", False),
        (f"# P\n\n    <!--\n\n{NEW}\n", True),
        (f"# P\n\n    ```\n\n{NEW}\n", True),
        (f"```\ncode\n```\n    {NEW}\n", False),
        (f"- ```md\n  {NEW}\n  ```\n", False),
        (f"1. - ```md\n     {NEW}\n     ```\n\n{NEW}\n", True),
        (f"- item\n\n    ```\n    {NEW}\n    ```\n", False),
        (f"> ```\n> {NEW}\n> ```\n", False),
        (f"> ```\n> code\n> ```\n\n{NEW}\n", True),
        (f"> ```\n> code\n\n{NEW}\n", True),
        (f"```\n> ```\n{NEW}\n```\n", False),
        (f"```\n    ```\n{NEW}\n```\n", False),
        (f"- Example:\n\n      {NEW}\n", False),
        (f"- a\n    - b\n\n      {NEW}\n", True),
        (f"- > ```md\n  > code\n\n{NEW}\n", True),
        # A code span may take several lines, all of one paragraph:
        (f"Example `start\n{NEW}\nend`\n", False),
        (f"Example `start\n{NEW}\nend`\n\n{NEW}\n", True),
        (f"Example ``start\n` {NEW}\nend``\n", False),
        (f"> Example `start\n> {NEW}\n> end`\n", False),
        (f"- Example `start\n  {NEW}\n  end`\n", False),
        (f"> - Example `start\n>   {NEW}\n>   end`\n", False),
        (f"one ` alone\n<!--\nRun `make` first.\n{NEW}\n-->\n", False),
        (f"`start\nend` {NEW}\n", True),
        (f"one ` alone\n{NEW}\n", True),
        (f"one `` two\n{NEW}\none ` two\n", True),
        (f"one ` two\n\n{NEW}\n\none ` two\n", True),
        (f"one \\` two\n{NEW}\none ` two\n", True),
        (f"# one ` two\n{NEW}\none ` two\n", True),
        (f"- one ` two\n- {NEW}\n- one ` two\n", True),
        (f"one ` two\n{NEW}\n```\none ` two\n```\n", True),
    ],
)
def test_an_import_counts_only_where_claude_code_reads_it(text: str, imported: bool) -> None:
    assert _workflow.imports(text, _workflow.IMPORT) is imported


def test_the_old_import_is_told_from_the_new_one() -> None:
    assert _workflow.imports(f"{OLD}\n", _workflow.OLD_IMPORT)
    assert not _workflow.imports(f"{NEW}\n", _workflow.OLD_IMPORT)


@pytest.mark.parametrize("tset", TEMPLATES)
def test_the_templates_import_the_copy_only(tset: str) -> None:
    text = (TOOLKIT / tset / "CLAUDE.md").read_text()
    assert _workflow.imports(text, _workflow.IMPORT)
    assert not _workflow.imports(text, _workflow.OLD_IMPORT)


# ── the SessionStart hook ────────────────────────────────────────────────────


def test_the_hook_is_wired_for_every_start_of_a_session() -> None:
    entries = json.loads((TOOLKIT / "settings.json").read_text())["hooks"]["SessionStart"]
    (entry,) = entries
    assert "matcher" not in entry  # startup, resume, clear and compact
    (hook,) = entry["hooks"]
    assert hook["command"] == f'bash "$CLAUDE_PROJECT_DIR/harness/{HOOK}"'
    assert 0 < hook["timeout"] <= 30


def test_the_hook_makes_the_missing_copy_and_the_tree_stays_clean(tmp_path: Path) -> None:
    root = _repo(tmp_path, _template("templates", NEW))
    res = _hook(root)
    assert res.returncode == 0, res.stderr
    assert (root / COPY).read_bytes() == SOURCE.read_bytes()
    assert not (root / COPY).is_symlink()
    assert _status(root) == ""  # kept out of git with no edit of the project's .gitignore
    assert f"read {COPY}" in res.stdout  # a -p run loaded CLAUDE.md before the hook


def test_the_hook_syncs_a_copy_imported_beside_the_old_link(tmp_path: Path) -> None:
    root = _repo(tmp_path, _template("templates", f"{NEW}\n\n{OLD}"))
    assert _hook(root).returncode == 0
    assert (root / COPY).read_bytes() == SOURCE.read_bytes()


def test_the_hook_updates_a_stale_copy_and_then_says_nothing(tmp_path: Path) -> None:
    root = _repo(tmp_path, _template("templates", NEW))
    (root / COPY).write_text("old rules\n")
    assert f"read {COPY}" in _hook(root).stdout
    assert (root / COPY).read_bytes() == SOURCE.read_bytes()
    before = _tree(root)
    again = _hook(root)
    assert (again.returncode, again.stdout, again.stderr) == (0, "", "")
    assert _tree(root) == before


@pytest.mark.parametrize("target", ["harness", "elsewhere"])
def test_the_hook_replaces_a_link_and_never_writes_through_it(tmp_path: Path, target: str) -> None:
    root = _repo(tmp_path, _template("templates", NEW))
    other = tmp_path / "other.md"
    other.write_text("not ours\n")
    toolkit_text = SOURCE.read_bytes()
    (root / COPY).symlink_to("../harness/WORKFLOW.md" if target == "harness" else other)
    assert _hook(root).returncode == 0
    assert not (root / COPY).is_symlink()  # a link would not load: same text, still replaced
    assert (root / COPY).read_bytes() == toolkit_text == SOURCE.read_bytes()
    assert other.read_text() == "not ours\n"


def test_the_hook_writes_nothing_through_a_linked_harness_dir(tmp_path: Path) -> None:
    root = _repo(tmp_path, _template("templates", NEW))
    outside = tmp_path / "outside"
    (root / ".harness").rename(outside)
    (root / ".harness").symlink_to(outside)
    res = _hook(root)
    assert res.returncode == 0
    assert "[WARN]" in res.stdout and ".harness" in res.stdout
    assert not (outside / "WORKFLOW.md").exists()


def test_a_global_rule_that_re_includes_the_copy_does_not_stop_it(tmp_path: Path) -> None:
    """Git gives info/exclude more weight than the user's own excludes file."""
    root = _repo(tmp_path, _template("templates", OLD))
    ignore = tmp_path / ".gitignore"
    ignore.write_text("!*.md\n")
    (tmp_path / "empty.gitconfig").write_text(f"[core]\n\texcludesFile = {ignore}\n")
    res = _upgrade(root, "migrate", "--apply", "--yes")
    assert res.returncode == 0, res.stdout + res.stderr
    assert (root / COPY).is_file() and COPY not in _status(root)


def test_the_hook_never_changes_a_tracked_copy(tmp_path: Path) -> None:
    root = _repo(tmp_path, _template("templates", NEW))
    (root / COPY).write_text("committed\n")
    _git(root, "add", "-f", COPY)
    _git(root, "commit", "-qm", "copy")
    res = _hook(root)
    assert res.returncode == 0
    assert "[WARN]" in res.stdout and f"git rm --cached {COPY}" in res.stdout
    assert (root / COPY).read_text() == "committed\n"
    assert _status(root) == ""


def test_the_hook_does_not_dirty_a_tree_that_re_includes_the_copy(tmp_path: Path) -> None:
    root = _repo(tmp_path, _template("templates", NEW))
    (root / ".gitignore").write_text(f".harness/toolkit\n!{COPY}\n")
    _git(root, "commit", "-qam", "ignore")
    res = _hook(root)
    assert res.returncode == 0
    assert "[WARN]" in res.stdout and "ignore" in res.stdout
    assert _status(root) == ""


def _share_exclude(root: Path, how: str) -> None:
    """info/exclude is the same file as one that the project tracks."""
    (root / "ignored.txt").write_text("x\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "list")
    exclude = root / ".git/info/exclude"
    exclude.unlink()
    if how == "link":
        exclude.symlink_to("../../ignored.txt")
    else:
        exclude.hardlink_to(root / "ignored.txt")


@pytest.mark.parametrize("how", ["link", "hard link"])
def test_no_command_writes_in_a_shared_exclude_file(tmp_path: Path, how: str) -> None:
    root = _repo(tmp_path, _template("templates", NEW))
    _share_exclude(root, how)
    res = _hook(root)
    assert res.returncode == 0
    assert "[WARN]" in res.stdout and "info/exclude" in res.stdout
    assert _status(root) == ""


@pytest.mark.parametrize("ignored", [False, True])
@pytest.mark.parametrize("how", ["link", "hard link"])
def test_migrate_does_not_write_in_a_shared_exclude_file(
    tmp_path: Path, how: str, ignored: bool
) -> None:
    root = _repo(tmp_path, _template("templates", OLD))
    if ignored:  # the copy needs no entry there; the backups do
        (root / ".gitignore").write_text(f".harness/toolkit\n{COPY}\n")
    _share_exclude(root, how)
    res = _upgrade(root, "migrate", "--apply", "--yes")
    assert res.returncode == 1 and "info/exclude" in res.stderr
    assert _status(root) == ""


def test_the_hook_survives_a_copy_it_cannot_replace(tmp_path: Path) -> None:
    root = _repo(tmp_path, _template("templates", NEW))
    (root / COPY).mkdir()
    res = _hook(root)
    assert res.returncode == 0
    assert "[WARN]" in res.stdout and "Traceback" not in res.stdout + res.stderr
    assert [p.name for p in (root / ".harness").iterdir() if "tmp" in p.name] == []


def test_the_hook_works_in_a_linked_worktree_and_a_monorepo(tmp_path: Path) -> None:
    root = _repo(tmp_path, _template("templates", NEW))
    second = tmp_path / "second"
    _git(root, "worktree", "add", "-q", "--detach", str(second))
    (second / ".harness").mkdir(exist_ok=True)
    (second / ".harness/toolkit").symlink_to(TOOLKIT)
    assert _hook(second).returncode == 0
    assert (second / COPY).read_bytes() == SOURCE.read_bytes()
    assert _status(second) == "" and not (root / COPY).exists()


# ── a project that has not migrated ──────────────────────────────────────────


def test_an_unmigrated_project_is_not_touched_and_is_told_to_read_the_rules(
    tmp_path: Path,
) -> None:
    root = _repo(tmp_path, _template("templates", OLD))
    before = _tree(root)
    exclude = (root / ".git/info/exclude").read_text()
    res = _hook(root)
    assert res.returncode == 0
    assert "read harness/WORKFLOW.md" in res.stdout and "--migrate" in res.stdout
    assert _tree(root) == before
    assert (root / ".git/info/exclude").read_text() == exclude


def test_a_project_without_any_import_is_not_touched(tmp_path: Path) -> None:
    root = _repo(tmp_path, "# Mine\n")
    before = _tree(root)
    res = _hook(root)
    assert res.returncode == 0 and "read harness/WORKFLOW.md" in res.stdout
    assert _tree(root) == before


# ── make check: WARN, never red, nothing written ─────────────────────────────


def test_check_says_ok_when_the_copy_is_the_toolkits(tmp_path: Path) -> None:
    root = _repo(tmp_path, _template("templates", NEW))
    _hook(root)
    (line,) = _level(root)
    assert line.startswith("[OK]")


@pytest.mark.parametrize(
    ("claude", "copy", "said"),
    [
        (OLD, None, "--migrate"),
        ("no import", None, "--migrate"),
        (f"{NEW}\n\n{OLD}", "same", "--migrate"),
        (NEW, None, f"harness/{HOOK}"),
        (NEW, "stale", f"harness/{HOOK}"),
        (NEW, "link", f"harness/{HOOK}"),
    ],
)
def test_check_warns_and_names_the_fix(
    tmp_path: Path, claude: str, copy: str | None, said: str
) -> None:
    root = _repo(tmp_path, _template("templates", claude))
    if copy == "link":
        (root / COPY).symlink_to("../harness/WORKFLOW.md")
    elif copy:
        (root / COPY).write_bytes(SOURCE.read_bytes() if copy == "same" else b"old\n")
    before = _tree(root)
    (line,) = _level(root)
    assert line.startswith("[WARN]") and said in line
    assert _tree(root) == before


def test_check_warns_about_an_equal_copy_that_git_tracks(tmp_path: Path) -> None:
    root = _repo(tmp_path, _template("templates", NEW))
    (root / COPY).write_bytes(SOURCE.read_bytes())
    _git(root, "add", "-f", COPY)
    (line,) = _level(root)
    assert line.startswith("[WARN]") and f"git rm --cached {COPY}" in line


# ── install.sh --migrate / --rollback / --link ───────────────────────────────


def _upgrade(root: Path, command: str, *args: str) -> subprocess.CompletedProcess[str]:
    return _run(root, sys.executable, str(UPGRADE), command, str(root), *args)


@pytest.mark.parametrize("tset", TEMPLATES)
def test_migrate_changes_the_import_and_makes_the_copy(tmp_path: Path, tset: str) -> None:
    root = _repo(tmp_path, _template(tset, OLD), tset)
    before = _tree(root)
    dry = _upgrade(root, "migrate")
    assert dry.returncode == 0, dry.stdout + dry.stderr
    assert f"-{OLD}" in dry.stdout and f"+{NEW}" in dry.stdout and COPY in dry.stdout
    assert _tree(root) == before
    res = _upgrade(root, "migrate", "--apply", "--yes")
    assert res.returncode == 0, res.stdout + res.stderr
    assert (root / "CLAUDE.md").read_text() == _template(tset, NEW)  # that line and no other
    assert (root / COPY).read_bytes() == SOURCE.read_bytes()
    record = json.loads((root / ".harness/templates.json").read_text())
    assert record["templates"]["CLAUDE.md"]["version"] == "2"
    changed = {line[3:] for line in _status(root).splitlines()}
    assert changed == {"CLAUDE.md", ".harness/templates.json"}
    (line,) = _level(root)
    assert line.startswith("[OK]")
    assert "nothing to change" in _upgrade(root, "migrate").stdout


def test_migrate_replaces_an_old_import_left_beside_the_new_one(tmp_path: Path) -> None:
    root = _repo(tmp_path, _template("templates", f"{NEW}\n\n{OLD}"))
    assert _upgrade(root, "migrate", "--apply", "--yes").returncode == 0
    text = (root / "CLAUDE.md").read_text()
    assert _workflow.imports(text, _workflow.IMPORT)
    assert not _workflow.imports(text, _workflow.OLD_IMPORT)


@pytest.mark.parametrize("beside", [f"See {NEW} there.", f"- one {NEW}"])
def test_migrate_never_drops_the_old_import_for_one_in_the_middle_of_a_text(
    tmp_path: Path, beside: str
) -> None:
    """Whatever the reader makes of that text, the template's own line stays."""
    root = _repo(tmp_path, _template("templates", f"{beside}\n\n{OLD}"))
    assert _upgrade(root, "migrate", "--apply", "--yes").returncode == 0
    assert (root / "CLAUDE.md").read_text() == _template("templates", f"{beside}\n\n{NEW}")


@pytest.mark.parametrize(
    "example",
    [
        "Example `start\n{}\nend`",
        "<pre>\n\n{}\n\n</pre>",  # the reader does not know this one: nothing is lost either
    ],
)
def test_migrate_never_drops_the_old_import_for_one_that_may_be_code(
    tmp_path: Path, example: str
) -> None:
    example = example.format(NEW)
    root = _repo(tmp_path, _template("templates", f"{example}\n\n{OLD}"))
    assert _upgrade(root, "migrate", "--apply", "--yes").returncode == 0
    assert (root / "CLAUDE.md").read_text() == _template("templates", f"{example}\n\n{NEW}")


def test_migrate_leaves_an_old_import_inside_a_code_span_of_several_lines(tmp_path: Path) -> None:
    example = f"Example `start\n{OLD}\nend`"
    root = _repo(tmp_path, _template("templates", f"{example}\n\n{OLD}"))
    assert _upgrade(root, "migrate", "--apply", "--yes").returncode == 0
    assert (root / "CLAUDE.md").read_text() == _template("templates", f"{example}\n\n{NEW}")


@pytest.mark.parametrize("claude", [f"Rules: {OLD} here.\n", f"```\n{OLD}\n```\n"])
def test_migrate_stops_on_an_import_that_is_not_the_templates(tmp_path: Path, claude: str) -> None:
    root = _repo(tmp_path, claude)
    before = _tree(root)
    res = _upgrade(root, "migrate", "--apply", "--yes")
    assert res.returncode == 1
    assert "CLAUDE.md" in res.stderr and "by hand" in res.stderr
    assert _tree(root) == before


def test_an_indented_example_is_not_an_import(tmp_path: Path) -> None:
    claude = _template("templates", OLD) + f"\nExample:\n\n    {NEW}\n"
    root = _repo(tmp_path, claude)
    before = _tree(root)
    assert _hook(root).returncode == 0
    assert _tree(root) == before
    assert _upgrade(root, "migrate", "--apply", "--yes").returncode == 0
    assert _workflow.imports((root / "CLAUDE.md").read_text(), _workflow.IMPORT)


@pytest.mark.parametrize("why", ["re-included", "tracked", "tracked, equal", "a directory"])
def test_migrate_changes_nothing_where_the_copy_cannot_be_made(tmp_path: Path, why: str) -> None:
    root = _repo(tmp_path, _template("templates", OLD))
    if why == "re-included":
        (root / ".gitignore").write_text(f".harness/toolkit\n!{COPY}\n")
    elif why.startswith("tracked"):
        (root / COPY).write_bytes(SOURCE.read_bytes() if "equal" in why else b"committed\n")
    else:
        (root / COPY).mkdir()
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "--allow-empty", "-m", "before")
    before = _tree(root)
    exclude = (root / ".git/info/exclude").read_text()
    res = _upgrade(root, "migrate", "--apply", "--yes")
    assert (root / ".git/info/exclude").read_text() == exclude
    assert res.returncode == 1
    assert COPY in res.stderr and "nothing was changed" in res.stderr
    assert _tree(root) == before
    assert not (root / ".harness/migrations").exists()


def test_migrating_again_says_that_git_tracks_the_copy(tmp_path: Path) -> None:
    root = _repo(tmp_path, _template("templates", OLD))
    assert _upgrade(root, "migrate", "--apply", "--yes").returncode == 0
    _git(root, "add", "-f", COPY)
    res = _upgrade(root, "migrate", "--apply", "--yes")
    assert res.returncode == 1 and f"git rm --cached {COPY}" in res.stderr


def test_migrating_again_fails_when_the_copy_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repo(tmp_path, _template("templates", OLD))
    assert _upgrade(root, "migrate", "--apply", "--yes").returncode == 0
    (root / COPY).unlink()
    for name, value in _env(tmp_path).items():
        monkeypatch.setenv(name, value)

    def full(_: Path) -> None:
        raise OSError("no space left")

    monkeypatch.setattr(_workflow, "write", full)
    assert _upgrade_module.main(["migrate", str(root), "--apply", "--yes"]) == 1
    out = capsys.readouterr().out
    assert "no space left" in out and "already migrated" not in out


def test_a_copy_that_fails_late_undoes_the_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repo(tmp_path, _template("templates", OLD))
    for name, value in _env(tmp_path).items():
        monkeypatch.setenv(name, value)

    def full(_: Path) -> None:
        raise OSError("no space left")

    monkeypatch.setattr(_workflow, "write", full)
    assert _upgrade_module.main(["migrate", str(root), "--apply", "--yes"]) == 1
    assert "every file restored" in capsys.readouterr().err
    assert (root / "CLAUDE.md").read_text() == _template("templates", OLD)
    assert not (root / COPY).exists()
    assert _status(root) == ""


def test_rolling_back_another_migration_keeps_the_file(tmp_path: Path) -> None:
    """Only the rollback that takes the import away takes the copy."""
    root = _repo(tmp_path, _template("templates", NEW))
    assert _upgrade(root, "migrate", "--apply", "--yes").returncode == 0  # only the record
    (name,) = [p.name for p in (root / ".harness/migrations").iterdir()]
    (root / "CLAUDE.md").write_text("# Mine\n")
    (root / COPY).write_text("mine\n")
    assert _upgrade(root, "rollback", name, "--apply", "--yes").returncode == 0
    assert (root / COPY).read_text() == "mine\n"


def test_rollback_restores_the_import_and_removes_the_copy(tmp_path: Path) -> None:
    root = _repo(tmp_path, _template("templates", OLD))
    assert _upgrade(root, "migrate", "--apply", "--yes").returncode == 0
    (name,) = [p.name for p in (root / ".harness/migrations").iterdir()]
    (root / COPY).write_text("a later toolkit\n")  # derived: never stops the rollback
    res = _upgrade(root, "rollback", name, "--apply", "--yes")
    assert res.returncode == 0, res.stdout + res.stderr
    assert (root / "CLAUDE.md").read_text() == _template("templates", OLD)
    assert not (root / COPY).exists()
    assert _status(root) == ""


def _link_harness_dir(root: Path) -> Path:
    """.harness/ becomes a link to a directory with a WORKFLOW.md of the user."""
    outside = root.parent / "outside"
    (root / ".harness").rename(outside)
    (root / ".harness").symlink_to(outside)
    (outside / "WORKFLOW.md").write_text("mine\n")
    return outside / "WORKFLOW.md"


def test_the_copy_is_never_deleted_through_a_linked_harness_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repo(tmp_path, "# Mine\n")
    mine = _link_harness_dir(root)
    for name, value in _env(tmp_path).items():
        monkeypatch.setenv(name, value)
    _upgrade_module._drop_copy(root)
    assert mine.read_text() == "mine\n"
    out = capsys.readouterr().out
    assert "[WARN]" in out and ".harness is a link" in out


def test_rollback_refuses_a_linked_harness_dir(tmp_path: Path) -> None:
    root = _repo(tmp_path, _template("templates", OLD))
    assert _upgrade(root, "migrate", "--apply", "--yes").returncode == 0
    (name,) = [p.name for p in (root / ".harness/migrations").iterdir()]
    mine = _link_harness_dir(root)
    res = _upgrade(root, "rollback", name, "--apply", "--yes")
    assert res.returncode == 1 and ".harness is a link" in res.stderr
    assert mine.read_text() == "mine\n"
    assert (root / "CLAUDE.md").read_text() == _template("templates", NEW)


@pytest.mark.parametrize(("line", "copied"), [(NEW, True), (OLD, False)])
def test_linking_a_clone_makes_the_copy_it_imports(tmp_path: Path, line: str, copied: bool) -> None:
    origin = _repo(tmp_path, _template("templates", line))
    clone = tmp_path / "clone"
    _git(origin, "clone", "-q", str(origin), str(clone))
    res = _upgrade(clone, "link")
    assert res.returncode == 0, res.stdout + res.stderr
    assert (clone / COPY).exists() is copied
    assert _status(clone) == ""


# ── make parallel-start / parallel-join ──────────────────────────────────────


@pytest.mark.parametrize(
    ("line", "copy", "refused"),
    [(NEW, "", True), (NEW, "old\n", True), (NEW, None, False), (OLD, "", False)],
)
def test_no_session_opens_in_a_new_worktree_without_the_rules_it_imports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, line: str, copy: str | None, refused: bool
) -> None:
    root = _repo(tmp_path, _template("templates", line))
    if copy is None:
        _hook(root)
    elif copy:
        (root / COPY).write_text(copy)
    fake = tmp_path / "fake_install.sh"  # one that leaves the worktree as it is
    fake.write_text("exit 0\n")
    monkeypatch.setattr(_parallel_launch, "INSTALL", fake)
    if refused:
        with pytest.raises(_parallel.Refused, match=r"\.harness/WORKFLOW\.md"):
            _parallel_launch._install(root, root)
    else:
        _parallel_launch._install(root, root)


# ── Claude never writes the copy; the sync stays open to it ──────────────────


def test_the_guards_protect_the_copy(project: Project) -> None:
    project.write(COPY, "rules\n")
    assert project.run("guard_write.sh", write_payload(project.root / COPY)).returncode == 2
    for command in (f"echo x >> {COPY}", f"rm {COPY}", f"sed -i s/a/b/ {COPY}"):
        assert project.run("guard_bash.sh", bash_payload(command)).returncode == 2, command
    sync = bash_payload(f"bash harness/{HOOK}")
    assert project.run("guard_bash.sh", sync).returncode == 0


# ── a session with another role ──────────────────────────────────────────────


def test_the_workflow_says_who_is_not_the_leader() -> None:
    """The rules now reach every session, subagents and `--agent` ones included."""
    text = " ".join(SOURCE.read_text().split())
    role = text[text.index("## Mandatory role: leader") : text.index("### Hard harness rules")]
    for needle in ("subagent", "--agent", "only that role", "not the leader", "still holds"):
        assert needle in role, needle


# ── a real install ───────────────────────────────────────────────────────────


def _install(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    root.mkdir(parents=True, exist_ok=True)
    return _run(root, "bash", str(TOOLKIT / "install.sh"), str(root), *args)


@pytest.mark.e2e
def test_a_fresh_install_has_the_copy_out_of_git(tmp_path: Path) -> None:
    root = tmp_path / "fresh"
    res = _install(root, "--lang", "python")
    assert res.returncode == 0, res.stdout + res.stderr
    assert (root / COPY).read_bytes() == SOURCE.read_bytes()
    assert COPY in (root / ".gitignore").read_text().splitlines()
    assert _status(root) == ""
    assert COPY not in _git(root, "ls-files").splitlines()


@pytest.mark.e2e
@pytest.mark.parametrize(("line", "copied"), [(NEW, True), (OLD, False)])
def test_installing_in_a_new_worktree_changes_no_file_of_the_project(
    tmp_path: Path, line: str, copied: bool
) -> None:
    """parallel-start does exactly this, and refuses a worktree that install.sh changed."""
    first = tmp_path / "first"
    assert _install(first, "--lang", "python").returncode == 0
    (first / "CLAUDE.md").write_text(_template("templates", line))
    ignored = (first / ".gitignore").read_text().replace(f"{COPY}\n", "")
    (first / ".gitignore").write_text(ignored)  # as a project installed before #137
    (first / COPY).unlink()
    _git(first, "add", "-A")
    _git(first, "commit", "-q", "--allow-empty", "-m", "before")
    second = tmp_path / "second"
    _git(first, "worktree", "add", "-q", "--detach", str(second))
    res = _install(second)
    assert res.returncode == 0, res.stdout + res.stderr
    assert _status(second) == ""
    assert (second / COPY).exists() is copied
    assert COPY not in _git(second, "ls-files").splitlines()
