"""Claude may read, never write, the skills and packs of the toolkit (Track 2, A5).

Claude Code allows a read through a link only if both the path asked for and the file it
really is are allowed. The first is the same in every project (settings.json, shared); the
second is this machine's path to the toolkit, so `make harness-link` and install.sh add it
to `.claude/settings.local.json`, out of git, and keep what the file already has.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import _read_rules
import pytest
from conftest import TOOLKIT, Project, write_payload
from i3a_helpers import BLOCKED, installed
from test_skill_links import _commit, _git, _integrity, _link, _make_toolkit, _repo, _upgrade
from test_skill_links import env as skills_env  # noqa: F401

__all__ = ["skills_env"]  # a fixture

LOCAL = ".claude/settings.local.json"
SETTINGS = json.loads((TOOLKIT / "settings.json").read_text("utf-8"))
PY_SKILLS = ("py-init", "py-pydantic", "py-pytest", "py-style", "py-typing")
TEMPORARY = ".claude/.settings.local.json.tmp"
LINK_RULE = "Read(/.claude/skills/**)"
# Where Claude Code announces a skill that ~/.claude/skills (link-global.sh) also has.
HOME_RULE = "Read(~/.claude/skills/**)"
WARNING = "Claude cannot read the files of the toolkit's skills here"


@pytest.fixture
def env(skills_env: dict[str, str], tmp_path: Path) -> dict[str, str]:
    """Without the user's own ignore file, where Claude Code adds this very file."""
    return {**skills_env, "XDG_CONFIG_HOME": str(tmp_path / "xdg")}


@pytest.fixture
def toolkit(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _make_toolkit(tmp_path_factory.mktemp("machine") / "toolkit")


def _rules(toolkit: Path) -> list[str]:
    real = toolkit.resolve()
    return [f"Read(/{real}/skills/**)", f"Read(/{real}/packs/**)"]


def _local(root: Path) -> dict[str, Any]:
    data = json.loads((root / LOCAL).read_text("utf-8"))
    assert isinstance(data, dict)
    return data


def _write_local(root: Path, text: str) -> Path:
    path = root / LOCAL
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, "utf-8")
    return path


# ── what make harness-link writes ────────────────────────────────────────────


@pytest.mark.parametrize("toml", [None, '[standards]\npacks = ["react"]\n'])
def test_linking_adds_the_read_rules_and_shows_them(
    tmp_path: Path, env: dict[str, str], toolkit: Path, toml: str | None
) -> None:
    root = _repo(tmp_path, env, toml)
    out = _link(toolkit, env, root)
    assert _local(root) == {"permissions": {"allow": _rules(toolkit)}}
    assert LOCAL in out
    for rule in _rules(toolkit):
        assert f"+ {rule}" in out
    assert ".claude" not in _git(root, env, "status", "--porcelain", "-uall")


def test_what_the_file_has_is_kept(tmp_path: Path, env: dict[str, str], toolkit: Path) -> None:
    root = _repo(tmp_path, env, None)
    mine = {
        "sandbox": {"enabled": True},
        "permissions": {"defaultMode": "plan", "allow": ["Bash(ls)"], "deny": ["Read(/ñ/**)"]},
        "env": {"A": "1"},
    }
    path = _write_local(root, json.dumps(mine, ensure_ascii=False))
    path.chmod(0o600)
    _link(toolkit, env, root)
    expected = json.loads(json.dumps(mine))
    expected["permissions"]["allow"] += _rules(toolkit)
    assert _local(root) == expected
    assert list(_local(root)) == list(mine)
    assert "ñ" in path.read_text("utf-8")
    assert path.stat().st_mode & 0o777 == 0o600
    assert [p.name for p in path.parent.iterdir() if p.name.startswith(".")] == []


def test_its_content_is_never_open_to_others_on_the_way(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It may have secrets in `env`, and its new text goes through another file."""
    _write_local(tmp_path, '{"env": {"TOKEN": "x"}}').chmod(0o600)
    (tmp_path / TEMPORARY).write_text("of a write that was killed")
    (tmp_path / TEMPORARY).chmod(0o644)
    modes: list[int] = []
    real = Path.write_text

    def spy(path: Path, *args: Any, **kwargs: Any) -> int:
        written = real(path, *args, **kwargs)
        modes.append(path.stat().st_mode & 0o777)
        assert path == tmp_path / TEMPORARY  # the name git is asked about
        return written

    monkeypatch.setattr(Path, "write_text", spy)
    _read_rules.add(tmp_path, ("Read(//a/**)",))
    assert modes == [0o600]
    assert _local(tmp_path)["env"] == {"TOKEN": "x"}


def test_linking_again_changes_nothing(tmp_path: Path, env: dict[str, str], toolkit: Path) -> None:
    root = _repo(tmp_path, env, None)
    _link(toolkit, env, root)
    before = (root / LOCAL).read_bytes(), (root / LOCAL).stat().st_mtime_ns
    out = _link(toolkit, env, root)
    assert ((root / LOCAL).read_bytes(), (root / LOCAL).stat().st_mtime_ns) == before
    assert LOCAL not in out


def test_only_the_missing_rule_is_added(tmp_path: Path, env: dict[str, str], toolkit: Path) -> None:
    root = _repo(tmp_path, env, None)
    skills, packs = _rules(toolkit)
    _write_local(root, json.dumps({"permissions": {"allow": [packs]}}))
    out = _link(toolkit, env, root)
    assert _local(root)["permissions"]["allow"] == [packs, skills]
    assert f"+ {skills}" in out and f"+ {packs}" not in out


@pytest.mark.parametrize(
    "text",
    [
        "{broken",
        "[]",
        '{"permissions": []}',
        '{"permissions": {"allow": "Bash(ls)"}}',
        '{"permissions": {"allow": null}}',
    ],
)
def test_a_file_it_does_not_understand_is_left_and_said(
    tmp_path: Path, env: dict[str, str], toolkit: Path, text: str
) -> None:
    root = _repo(tmp_path, env, None)
    path = _write_local(root, text)
    out = _link(toolkit, env, root)  # the clone is linked all the same
    assert path.read_text("utf-8") == text
    assert "[WARN]" in out and LOCAL in out and _rules(toolkit)[0] in out


def test_a_linked_file_is_not_followed(tmp_path: Path, env: dict[str, str], toolkit: Path) -> None:
    root = _repo(tmp_path, env, None)
    mine = tmp_path / "mine.json"
    mine.write_text("{}")
    (root / ".claude").mkdir()
    (root / LOCAL).symlink_to(mine)
    out = _link(toolkit, env, root)
    assert mine.read_text() == "{}" and (root / LOCAL).is_symlink()
    assert "[WARN]" in out and LOCAL in out


def test_a_versioned_file_never_gets_the_path_of_one_machine(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env, None)
    _write_local(root, "{}")
    _git(root, env, "add", "-f", LOCAL)
    _commit(root, env, "local settings")
    out = _link(toolkit, env, root)
    assert (root / LOCAL).read_text() == "{}"
    assert "[WARN]" in out and "git tracks it" in out


def test_a_file_git_would_show_is_not_made(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env, None)
    (root / ".gitignore").write_text(f"!{LOCAL}\n")
    _commit(root, env, "rule")
    out = _link(toolkit, env, root)
    assert not (root / LOCAL).exists()
    assert "[WARN]" in out and LOCAL in out


def test_it_stays_out_of_git_in_a_branch_without_the_ignore_rule(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env, None)
    _git(root, env, "switch", "-qc", "newer")
    (root / ".gitignore").write_text(f"{LOCAL}\n")
    _commit(root, env, "rule")
    _link(toolkit, env, root)
    _git(root, env, "switch", "-q", "main")
    leftover = root / TEMPORARY  # of a write that was killed
    leftover.write_text("{}")
    assert (root / LOCAL).exists()
    assert ".claude" not in _git(root, env, "status", "--porcelain", "-uall")


@pytest.mark.parametrize("why", ["linked exclude", "temporary re-included"])
def test_it_is_not_written_where_git_could_get_it_later(
    tmp_path: Path, env: dict[str, str], toolkit: Path, why: str
) -> None:
    root = _repo(tmp_path, env, None)
    ignore = f"{LOCAL}\n"
    if why == "linked exclude":
        shared = tmp_path / "shared"
        shared.write_text("")
        (root / ".git/info").mkdir(exist_ok=True)
        (root / ".git/info/exclude").unlink(missing_ok=True)
        (root / ".git/info/exclude").symlink_to(shared)
        # what the links themselves need, which is not the matter here
        ignore += "harness\n.claude/agents\n.claude/codex\n.claude/skills\n"
        ignore += ".claude/settings.json\n.harness/toolkit\n"
    else:
        ignore += "!.claude/.settings.local.json.*-????????\n!.claude/*.tmp\n"
    (root / ".gitignore").write_text(ignore)
    _commit(root, env, "rules")
    out = _link(toolkit, env, root)
    assert not (root / LOCAL).exists()
    assert "[WARN]" in out and LOCAL in out


def test_outside_git_nothing_can_keep_it_out_so_it_is_not_made(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = tmp_path / "plain"
    root.mkdir()
    out = _link(toolkit, env, root)
    assert not (root / LOCAL).exists()
    assert "[WARN]" in out and "git init" in out


def test_a_toolkit_whose_path_is_a_pattern_gives_no_rule(
    tmp_path: Path, env: dict[str, str]
) -> None:
    """`[x]` would match another folder than the one it names."""
    toolkit = _make_toolkit(tmp_path / "tool[x]kit")
    root = _repo(tmp_path, env, None)
    out = _link(toolkit, env, root)
    assert not (root / LOCAL).exists()
    assert "[WARN]" in out and "tool[x]kit" in out


def test_a_worktree_and_a_monorepo_get_their_own(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env, None)
    _git(root, env, "worktree", "add", "-q", "-b", "side", str(tmp_path / "side"))
    (root / "app").mkdir()
    for project in (tmp_path / "side", root / "app"):
        _link(toolkit, env, project)
        assert _local(project)["permissions"]["allow"] == _rules(toolkit)
        assert _git(project, env, "status", "--porcelain", "-uall", "--", LOCAL) == ""


def test_migrate_links_does_not_write_it(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    """It writes only what it announces."""
    root = _repo(tmp_path, env, None)
    (root / ".claude").mkdir()
    for rel, entry in (("harness", "lib"), (".claude/skills", "skills")):
        (root / rel).symlink_to(toolkit / entry)
    _commit(root, env, "absolute links")
    res = _upgrade(toolkit, env, "migrate-links", root, "--apply", "--yes")
    assert res.returncode == 0, res.stdout + res.stderr
    assert not (root / LOCAL).exists()


# ── make check ───────────────────────────────────────────────────────────────


def test_check_says_what_an_older_clone_lacks(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env, None)
    _link(toolkit, env, root)
    assert not [line for line in _integrity(toolkit, env, root)[1] if WARNING in line]
    (root / LOCAL).unlink()
    code, lines = _integrity(toolkit, env, root)
    (line,) = [line for line in lines if WARNING in line]
    assert code == 0 and "[WARN]" in line and "make harness-link" in line


def test_check_accepts_the_file_of_the_main_checkout(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    """Claude Code reads it too from a worktree."""
    root = _repo(tmp_path, env, None)
    _link(toolkit, env, root)
    side = tmp_path / "side"
    _git(root, env, "worktree", "add", "-q", "-b", "side", str(side))
    _link(toolkit, env, side)
    (side / LOCAL).unlink()
    assert not [line for line in _integrity(toolkit, env, side)[1] if WARNING in line]


# ── read, never write ────────────────────────────────────────────────────────


def test_the_shared_settings_allow_reading_through_the_links() -> None:
    allow = SETTINGS["permissions"]["allow"]
    assert [rule for rule in allow if not rule.startswith("Bash(")] == [LINK_RULE, HOME_RULE]
    assert "additionalDirectories" not in SETTINGS["permissions"]  # it would open writing too


def test_asking_for_the_standards_needs_no_approval() -> None:
    """Only that command of the script, which prints names: not `check` nor another script."""
    allow = SETTINGS["permissions"]["allow"]
    assert [rule for rule in allow if "python" in rule] == [
        "Bash(python3 harness/_standards.py for:*)"
    ]


@pytest.mark.parametrize("rel", ["skills/py-style/SKILL.md", "packs/index.toml", "packs/new/x.md"])
def test_claude_still_cannot_write_in_the_toolkit(
    project: Project, tmp_path: Path, rel: str
) -> None:
    proj = installed(project, tmp_path)
    assert proj.run("guard_write.sh", write_payload(TOOLKIT / rel)).returncode == BLOCKED


# ── the py-* skills, in the three shapes of a project (D10) ──────────────────


def _readable(root: Path, asked: Path) -> bool:
    """As Claude Code decides it: the path asked for and the real file, both allowed."""
    folders = [root / ".claude/skills"]
    assert LINK_RULE in SETTINGS["permissions"]["allow"]
    for rule in _local(root)["permissions"]["allow"]:
        folders.append(Path(rule.removeprefix("Read(/").removesuffix("/**)")))
    real = Path(os.path.realpath(asked))
    return all(any(path.is_relative_to(f) for f in folders) for path in (asked, real))


def _single_link(root: Path, env: dict[str, str], toolkit: Path) -> None:
    _link(toolkit, env, root)
    assert (root / ".claude/skills").is_symlink()


def _new_with_packs(root: Path, env: dict[str, str], toolkit: Path) -> None:
    (root / "harness.toml").write_text('[standards]\npacks = ["react"]\n')
    _link(toolkit, env, root)
    assert (root / ".claude/skills/react").is_symlink()


def _converted(root: Path, env: dict[str, str], toolkit: Path) -> None:
    _single_link(root, env, toolkit)
    (root / "harness.toml").write_text('[standards]\npacks = ["react"]\n')
    res = subprocess.run(
        ["python3", str(toolkit / "lib/_migrate_skills.py"), "convert", str(root)]
        + ["--apply", "--yes"],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert not (root / ".claude/skills").is_symlink()


@pytest.mark.parametrize("shape", [_single_link, _new_with_packs, _converted])
def test_the_py_skills_and_their_assets_can_be_read(
    tmp_path: Path, env: dict[str, str], toolkit: Path, shape: Any
) -> None:
    root = _repo(tmp_path, env, None)
    shape(root, env, toolkit)
    for name in PY_SKILLS:
        source = TOOLKIT / "skills" / name
        files = [p.relative_to(source) for p in source.rglob("*") if p.is_file()]
        assert Path("SKILL.md") in files
        for rel in files:
            asked = root / ".claude/skills" / name / rel
            assert asked.read_bytes() == (source / rel).read_bytes()
            assert _readable(root, asked), asked
    assert not _readable(root, root / "harness/_guard.py")


# ── install.sh ───────────────────────────────────────────────────────────────


def _install(dest: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        ["bash", str(TOOLKIT / "install.sh"), str(dest), *args],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    return res


@pytest.mark.e2e
def test_a_new_project_has_them_out_of_git(tmp_path: Path, env: dict[str, str]) -> None:
    root = tmp_path / "fresh"
    res = _install(root, env, "--lang", "python")
    assert _local(root)["permissions"]["allow"] == _rules(TOOLKIT)
    assert f"+ {_rules(TOOLKIT)[0]}" in res.stdout
    assert LOCAL in (root / ".gitignore").read_text().splitlines()
    assert LOCAL not in _git(root, env, "ls-files").splitlines()
    assert _git(root, env, "status", "--porcelain", "-uall") == ""


@pytest.mark.e2e
@pytest.mark.parametrize("has_rules", [False, True])
def test_an_older_project_copied_without_git_does_not_commit_them(
    tmp_path: Path, env: dict[str, str], has_rules: bool
) -> None:
    """install.sh makes its repository and root commit; its .gitignore lacks the file."""
    root = tmp_path / "copied"
    _install(root, env, "--lang", "python")
    ignores = (root / ".gitignore").read_text().replace(f"{LOCAL}\n", "")
    (root / ".gitignore").write_text(ignores)
    shutil.rmtree(root / ".git")
    if not has_rules:
        (root / LOCAL).unlink()
    _install(root, env, "--lang", "python")
    assert _local(root)["permissions"]["allow"] == _rules(TOOLKIT)
    tracked = _git(root, env, "ls-files").splitlines()
    assert "Makefile" in tracked and LOCAL not in tracked


@pytest.mark.e2e
def test_the_root_commit_leaves_it_out_whatever_the_ignore_rules_say(
    tmp_path: Path, env: dict[str, str]
) -> None:
    root = tmp_path / "copied"
    _install(root, env, "--lang", "python")
    shutil.rmtree(root / ".git")
    (root / ".claude/.gitignore").write_text("!settings.local.json\n!.settings.local.json.*\n")
    secret = '{"env": {"TOKEN": "s3cret"}}'
    (root / LOCAL).write_text(secret)
    (root / TEMPORARY).write_text(secret)
    res = _install(root, env, "--lang", "python")
    assert "[WARN]" in res.stdout and LOCAL in res.stdout
    tracked = _git(root, env, "ls-files").splitlines()
    assert ".claude/.gitignore" in tracked
    assert not [rel for rel in tracked if "settings.local.json" in rel]
    # nor was it ever staged: git keeps what it stages
    blob = _git(root, env, "hash-object", LOCAL)
    found = subprocess.run(["git", "cat-file", "-e", blob], cwd=root, env=env, check=False)
    assert found.returncode != 0


@pytest.mark.e2e
def test_the_root_commit_leaves_it_out_even_if_it_was_staged(
    tmp_path: Path, env: dict[str, str]
) -> None:
    root = tmp_path / "staged"
    root.mkdir()
    _git(root, env, "init", "-q", "-b", "main")
    mine = _write_local(root, '{"env": {"TOKEN": "x"}}')
    _git(root, env, "add", LOCAL)
    mine.write_text('{"env": {"TOKEN": "y"}}')  # and changed after that
    _install(root, env, "--lang", "python")
    tracked = _git(root, env, "ls-files").splitlines()
    assert "Makefile" in tracked and LOCAL not in tracked
    assert "TOKEN" in mine.read_text()


@pytest.mark.e2e
def test_installing_in_a_worktree_of_an_older_project_changes_no_file(
    tmp_path: Path, env: dict[str, str]
) -> None:
    """parallel-start does it, and refuses a worktree that install.sh changed."""
    first = tmp_path / "first"
    _install(first, env, "--lang", "python")
    ignores = (first / ".gitignore").read_text().replace(f"{LOCAL}\n", "")
    (first / ".gitignore").write_text(ignores)
    (first / LOCAL).unlink()
    _commit(first, env, "before")
    second = tmp_path / "second"
    _git(first, env, "worktree", "add", "-q", "--detach", str(second))
    _install(second, env)
    assert _local(second)["permissions"]["allow"] == _rules(TOOLKIT)
    assert _git(second, env, "status", "--porcelain", "-uall") == ""
