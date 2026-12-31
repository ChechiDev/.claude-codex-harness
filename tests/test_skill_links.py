"""One link per skill and the notices of the chosen packs (Track 2, A3).

A project that chooses packs in harness.toml [standards] gets a real `.claude/skills/`
with one relative link per skill of the toolkit and per chosen pack, and one generated
notice per pack in `.claude/rules/`. `make harness-link` makes them again; `make check`
says what is missing, left over or leads elsewhere; Claude cannot write any of them. A
project that chooses none keeps its single link.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import TOOLKIT, Project, bash_payload, human_env, write_payload
from i3a_helpers import BLOCKED, HARNESS_MSG, installed

INDEX = """
[react]
summary = "Components, hooks and state in React"
globs = ["**/*.tsx", "**/*.jsx"]
gates = ["plan", "code"]
size = 10
formerly = ["react-patterns"]

[typescript]
summary = "Types and modules in TypeScript"
globs = ["**/*.ts", "**/*.tsx"]
gates = ["code"]
size = 10
"""
SKILLS = (
    *("docs", "github", "implement"),
    *("py-init", "py-pydantic", "py-pytest", "py-style", "py-typing"),
)
ANCHOR = ".harness/toolkit"
NOTICE = ".claude/rules/harness-packs-react.md"
CHOSEN = '[standards]\npacks = ["react"]\n'
OTHER_LINKS = {
    ".claude/agents": "../.harness/toolkit/agents",
    ".claude/codex": "../.harness/toolkit/codex",
    ".claude/settings.json": "../.harness/toolkit/settings.json",
    "harness": ".harness/toolkit/lib",
}
IDENTITY = {
    "GIT_AUTHOR_NAME": "dev",
    "GIT_AUTHOR_EMAIL": "dev@example.com",
    "GIT_COMMITTER_NAME": "dev",
    "GIT_COMMITTER_EMAIL": "dev@example.com",
}


def _make_toolkit(dest: Path) -> Path:
    """A copy of the toolkit with two test packs (the real index has none)."""
    dest.mkdir(parents=True)
    ignore = shutil.ignore_patterns("__pycache__", "synced")
    for name in ("lib", "agents", "codex", "skills", "global", "templates", "templates-c"):
        shutil.copytree(TOOLKIT / name, dest / name, symlinks=True, ignore=ignore)
    for name in ("install.sh", "link-global.sh", "settings.json"):
        shutil.copy2(TOOLKIT / name, dest / name)
    for name in ("react", "typescript"):
        (dest / "packs" / name).mkdir(parents=True)
        (dest / "packs" / name / "SKILL.md").write_text(f"---\nname: {name}\n---\n")
    (dest / "packs/index.toml").write_text(INDEX)
    return dest


@pytest.fixture
def toolkit(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _make_toolkit(tmp_path_factory.mktemp("machine") / "toolkit")


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    cfg = tmp_path / "empty.gitconfig"
    cfg.touch()
    dropped = ("GIT_", "HARNESS_", "CLAUDE_")
    base = {k: v for k, v in human_env().items() if not k.startswith(dropped)}
    home = str(tmp_path / "claude-home")
    return {
        **base,
        **IDENTITY,
        "GIT_CONFIG_GLOBAL": str(cfg),
        "GIT_CONFIG_NOSYSTEM": "1",
        "CLAUDE_HOME": home,
    }


def _git(root: Path, env: dict[str, str], *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=root, env=env, text=True, capture_output=True)
    assert res.returncode == 0, res.stderr
    return res.stdout.rstrip("\n")


def _repo(tmp_path: Path, env: dict[str, str], toml: str | None = CHOSEN) -> Path:
    """A project where no harness link exists yet."""
    root = tmp_path / "proj"
    root.mkdir()
    (root / "README.md").write_text("x\n")
    if toml is not None:
        (root / "harness.toml").write_text(toml)
    _git(root, env, "init", "-q", "-b", "main")
    _commit(root, env, "root")
    return root


def _commit(root: Path, env: dict[str, str], msg: str) -> None:
    _git(root, env, "add", "-A")
    _git(root, env, "commit", "-qm", msg)


def _upgrade(
    toolkit: Path, env: dict[str, str], *args: str | Path
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["python3", str(toolkit / "lib/_upgrade.py"), *map(str, args)],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def _link(toolkit: Path, env: dict[str, str], root: Path) -> str:
    res = _upgrade(toolkit, env, "link", root)
    assert res.returncode == 0, res.stdout + res.stderr
    return res.stdout


def _sharing(tmp_path: Path, env: dict[str, str], ignores: str = "") -> Path:
    """A project that chose a pack and versions its other harness links."""
    root = _repo(tmp_path, env)
    (root / ".gitignore").write_text(f"{ANCHOR}\n{ignores}")
    (root / ".claude").mkdir()
    for rel, target in OTHER_LINKS.items():
        (root / rel).symlink_to(target)
    _commit(root, env, "links")
    return root


def _versioned(tmp_path: Path, env: dict[str, str], toolkit: Path) -> Path:
    """The same with those of the skills too, as a fresh install leaves them."""
    root = _sharing(tmp_path, env)
    _link(toolkit, env, root)
    _commit(root, env, "skills")
    return root


def _targets(root: Path) -> dict[str, str]:
    return {p.name: os.readlink(p) for p in (root / ".claude/skills").iterdir() if p.is_symlink()}


def _expected(*packs: str) -> dict[str, str]:
    base = "../../.harness/toolkit"
    return {name: f"{base}/skills/{name}" for name in SKILLS} | {
        name: f"{base}/packs/{name}" for name in packs
    }


def _integrity(toolkit: Path, env: dict[str, str], root: Path) -> tuple[int, list[str]]:
    """The exit code of the links step of `make check`, and its lines."""
    code = "import sys; sys.path.insert(0, sys.argv[1]); import _guard; "
    code += "sys.exit(_guard.check_harness_state())"
    res = subprocess.run(
        ["python3", "-c", code, str(toolkit / "lib")],
        cwd=root,
        env={**env, "CLAUDE_PROJECT_DIR": str(root)},
        text=True,
        capture_output=True,
        check=False,
    )
    assert "Traceback" not in res.stderr, res.stderr
    return res.returncode, res.stdout.splitlines()


# ── what make harness-link leaves ────────────────────────────────────────────


def test_choosing_a_pack_gives_one_relative_link_each(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    skills = root / ".claude/skills"
    assert skills.is_dir() and not skills.is_symlink()
    assert _targets(root) == _expected("react")
    assert (skills / "react/SKILL.md").is_file() and (skills / "py-style/assets").is_dir()
    assert _git(root, env, "status", "--porcelain") == ""  # kept out of git, one by one
    assert _integrity(toolkit, env, root) == (0, [])


@pytest.mark.parametrize("toml", [None, "[review]\nmax_rounds = 2\n", "[standards]\npacks = []\n"])
def test_choosing_none_keeps_the_single_link(
    tmp_path: Path, env: dict[str, str], toolkit: Path, toml: str | None
) -> None:
    root = _repo(tmp_path, env, toml)
    _link(toolkit, env, root)
    assert os.readlink(root / ".claude/skills") == "../.harness/toolkit/skills"
    assert not (root / ".claude/rules").exists()
    assert _integrity(toolkit, env, root) == (0, [])


def test_an_existing_single_link_is_not_converted(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env, None)
    _link(toolkit, env, root)
    (root / "harness.toml").write_text(CHOSEN)
    _link(toolkit, env, root)
    assert os.readlink(root / ".claude/skills") == "../.harness/toolkit/skills"
    assert not (root / ".claude/rules").exists()
    code, lines = _integrity(toolkit, env, root)
    assert code == 0 and len(lines) == 1
    assert "[WARN]" in lines[0] and "react" in lines[0] and "one link" in lines[0]


def test_a_tracked_single_link_deleted_by_hand_is_not_replaced(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env, None)
    _link(toolkit, env, root)
    _git(root, env, "add", "-f", ".claude/skills")
    _git(root, env, "commit", "-qm", "single link")
    (root / ".claude/skills").unlink()
    (root / "harness.toml").write_text(CHOSEN)
    _upgrade(toolkit, env, "link", root)
    assert not (root / ".claude/skills").is_dir()


def test_a_real_skills_folder_is_filled_and_its_own_skills_stay(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env, None)
    own = root / ".claude/skills/mine/SKILL.md"
    own.parent.mkdir(parents=True)
    own.write_text("mine\n")
    _commit(root, env, "own skill")
    _link(toolkit, env, root)
    assert _targets(root) == _expected()
    assert own.read_text() == "mine\n"
    assert _git(root, env, "status", "--porcelain") == ""
    assert _integrity(toolkit, env, root) == (0, [])


def test_an_own_skill_with_the_name_of_a_link_stops_before_any_change(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env)
    (root / ".claude/skills/react").mkdir(parents=True)
    res = _upgrade(toolkit, env, "link", root)
    assert res.returncode == 1
    assert ".claude/skills/react" in res.stderr and "not a link" in res.stderr
    assert not (root / "harness").exists()


def test_the_local_folders_of_the_toolkit_are_not_linked(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    """skills/.gitignore: what the tooling of one machine leaves there is not for a team."""
    for name in ("synced", ".claude"):
        (toolkit / "skills" / name / "x").mkdir(parents=True)
        (toolkit / "skills" / name / "x/SKILL.md").write_text("x\n")
    (toolkit / "skills/empty").mkdir()
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    assert _targets(root) == _expected("react")


def test_the_notice_asks_to_load_the_pack_for_its_files(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    notice = root / NOTICE
    assert notice.is_file() and not notice.is_symlink()
    lines = notice.read_text().splitlines()
    assert lines[:5] == ["---", "paths:", '  - "**/*.tsx"', '  - "**/*.jsx"', "---"]
    assert "`react`" in notice.read_text() and "Skill" in notice.read_text()
    assert len(lines) <= 10
    assert [p.name for p in notice.parent.iterdir()] == [notice.name]


# ── changing the selection ───────────────────────────────────────────────────


def test_changing_the_packs_changes_links_and_notices(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    own = root / ".claude/rules/mine.md"
    own.write_text("mine\n")
    (root / "harness.toml").write_text('[standards]\npacks = ["typescript"]\n')
    code, lines = _integrity(toolkit, env, root)
    text = "\n".join(lines)
    assert code == 0 and "[FAIL]" not in text
    assert "missing" in text and "typescript" in text
    assert "left over" in text and "react" in text and "make harness-link" in text

    _link(toolkit, env, root)
    assert _targets(root) == _expected("typescript")
    rules = sorted(p.name for p in (root / ".claude/rules").iterdir())
    assert rules == ["harness-packs-typescript.md", "mine.md"]
    assert _integrity(toolkit, env, root) == (0, [])


@pytest.mark.parametrize("toml", ["[standards]\npacks = []\n", ""])
def test_without_packs_the_folder_stays_with_the_general_skills(
    tmp_path: Path, env: dict[str, str], toolkit: Path, toml: str
) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    (root / "harness.toml").write_text(toml)
    _link(toolkit, env, root)
    assert _targets(root) == _expected()
    assert not (root / NOTICE).exists()
    assert _integrity(toolkit, env, root) == (0, [])


@pytest.mark.parametrize("name", ["raect", "react-patterns"])
def test_an_unknown_name_links_the_rest_and_removes_nothing(
    tmp_path: Path, env: dict[str, str], toolkit: Path, name: str
) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    (root / "harness.toml").write_text(f'[standards]\npacks = ["{name}", "typescript"]\n')
    out = _link(toolkit, env, root)
    assert "[WARN]" in out and f"'{name}'" in out and "'react'" in out
    assert _targets(root) == _expected("react", "typescript")
    assert (root / NOTICE).is_file()


def test_a_broken_index_removes_nothing(tmp_path: Path, env: dict[str, str], toolkit: Path) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    (toolkit / "packs/index.toml").write_text("[react\n")
    out = _link(toolkit, env, root)
    assert "[WARN]" in out and "index.toml" in out
    assert _targets(root) == _expected("react") and (root / NOTICE).is_file()


@pytest.mark.parametrize("toml", ["[standards]\npack = 1\n", "[broken\n"])
def test_an_unreadable_selection_stops_before_any_change(
    tmp_path: Path, env: dict[str, str], toolkit: Path, toml: str
) -> None:
    root = _repo(tmp_path, env, toml)
    res = _upgrade(toolkit, env, "link", root)
    assert res.returncode == 1
    assert "harness.toml" in res.stderr and "nothing was changed" in res.stderr
    assert not (root / "harness").exists() and not (root / ".claude").exists()


def test_a_notice_is_made_again_when_it_differs(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    good = (root / NOTICE).read_text()
    (root / NOTICE).write_text(good.replace("*.tsx", "*.old"))
    _, lines = _integrity(toolkit, env, root)
    assert len(lines) == 1 and "[WARN]" in lines[0] and "react" in lines[0]
    _link(toolkit, env, root)
    assert (root / NOTICE).read_text() == good


def test_a_linked_notice_is_not_followed_nor_replaced(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    """Claude Code does not load a notice that is a link."""
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    elsewhere = tmp_path / "elsewhere.md"
    shutil.move(root / NOTICE, elsewhere)
    before = elsewhere.read_text()
    (root / NOTICE).symlink_to(elsewhere)
    lines = _integrity(toolkit, env, root)[1]
    assert len(lines) == 1 and "not made by the harness" in lines[0]
    res = _upgrade(toolkit, env, "link", root)
    assert res.returncode == 1 and NOTICE in res.stderr
    assert (root / NOTICE).is_symlink() and elsewhere.read_text() == before


@pytest.mark.parametrize("toml", [CHOSEN, ""])
def test_a_rule_of_the_project_with_the_name_of_a_notice_is_kept(
    tmp_path: Path, env: dict[str, str], toolkit: Path, toml: str
) -> None:
    """Only a file that says the harness made it is replaced or deleted."""
    root = _repo(tmp_path, env, toml)
    (root / ".claude/skills").mkdir(parents=True)
    own = [root / ".claude/rules/harness-packs-internal.md", root / NOTICE]
    own[0].parent.mkdir()
    for path in own:
        path.write_text("mine\n")
    res = _upgrade(toolkit, env, "link", root)
    if toml:  # its notice goes there: nothing is done until the human decides
        assert res.returncode == 1 and NOTICE in res.stderr
        assert not (root / "harness").exists()
        own[1].unlink()
        own.pop()
    _link(toolkit, env, root)
    assert [path.read_text() for path in own] == ["mine\n"] * len(own)
    _, lines = _integrity(toolkit, env, root)
    assert len(lines) == 1 and "harness-packs-internal.md" in lines[0]
    assert "delete them if they are not yours" in lines[0]


@pytest.mark.parametrize("source", ["skills/docs", "packs/typescript"])
def test_an_alias_made_by_hand_is_kept(
    tmp_path: Path, env: dict[str, str], toolkit: Path, source: str
) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    _swap(root, "mine", f"../../.harness/toolkit/{source}")
    _link(toolkit, env, root)
    assert (root / ".claude/skills/mine").is_symlink()
    code, lines = _integrity(toolkit, env, root)
    assert code == 0 and len(lines) == 1 and ".claude/skills/mine" in lines[0]


def test_an_ignored_notice_of_a_versioned_project_is_said(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _sharing(tmp_path, env, ".claude/rules/\n")
    out = _link(toolkit, env, root)
    warning = next(ln for ln in out.splitlines() if "git ignores" in ln)
    assert "[WARN]" in warning and NOTICE in warning and "skills/react" not in warning
    command = next(ln.strip() for ln in out.splitlines() if ln.strip().startswith("git add"))
    subprocess.run(["bash", "-c", command], cwd=root, env=env, check=True)
    assert NOTICE in _git(root, env, "ls-files", ".claude").splitlines()


def test_a_pack_without_its_file_is_said(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    (toolkit / "packs/react/SKILL.md").unlink()
    root = _repo(tmp_path, env)
    assert "'react' cannot be linked" in _link(toolkit, env, root)
    assert _targets(root) == _expected() and not (root / NOTICE).exists()
    code, lines = _integrity(toolkit, env, root)
    assert code == 0 and len(lines) == 1 and "'react' cannot be linked" in lines[0]


def test_a_linked_rules_folder_is_refused(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env)
    (tmp_path / "rules").mkdir()
    (root / ".claude").mkdir()
    (root / ".claude/rules").symlink_to(tmp_path / "rules")
    for step in ([], ["--installer"]):
        res = _upgrade(toolkit, {**env, "CLAUDECODE": "1"} if step else env, "link", root, *step)
        assert res.returncode == 1 and ".claude/rules" in res.stderr
        assert list((tmp_path / "rules").iterdir()) == []
        assert not (root / "harness").exists()


def test_a_backup_of_a_notice_is_kept(tmp_path: Path, env: dict[str, str], toolkit: Path) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    names = (
        "react.md.bak",
        "react.md~",
        "2026-12-31-react.md",
        "react-backup.md",
        f"{'a' * 41}.md",
    )
    copies = [root / f".claude/rules/harness-packs-{name}" for name in names]
    for copy in copies:
        shutil.copy(root / NOTICE, copy)
    (root / "harness.toml").write_text("")
    _link(toolkit, env, root)
    assert all(copy.is_file() for copy in copies) and not (root / NOTICE).exists()


# ── versioned or kept out of git ─────────────────────────────────────────────


def test_a_versioned_project_versions_them_too(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _versioned(tmp_path, env, toolkit)
    tracked = _git(root, env, "ls-files", ".claude").splitlines()
    assert ".claude/skills/react" in tracked and NOTICE in tracked
    own = root / ".claude/rules/mine.md"
    own.write_text("mine\n")
    _commit(root, env, "own rule")
    own.unlink()

    (root / "harness.toml").write_text('[standards]\npacks = ["typescript"]\n')
    first = _link(toolkit, env, root)
    out = _link(toolkit, env, root)  # run again before the commit, it says the same
    assert first.splitlines()[-1] == out.splitlines()[-1]
    assert "git add" in out and ".claude/skills/typescript" in out
    changed = _git(root, env, "status", "--porcelain", "-uall").splitlines()
    assert " D .claude/skills/react" in changed and f" D {NOTICE}" in changed
    assert "?? .claude/skills/typescript" in changed
    command = next(ln.strip() for ln in out.splitlines() if ln.strip().startswith("git add"))
    subprocess.run(["bash", "-c", command], cwd=root, env=env, check=True)
    left = _git(root, env, "status", "--porcelain").splitlines()
    assert "D  .claude/skills/react" in left and f"D  {NOTICE}" in left
    assert " D .claude/rules/mine.md" in left  # the project's own change is not staged
    assert not [ln for ln in left if "harness-packs" in ln and ln[1] != " "]


def test_deleted_files_of_the_project_that_are_not_text_do_not_break_the_link(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _versioned(tmp_path, env, toolkit)
    logo = root / ".claude/skills/custom/logo.png"
    # The name of a notice, a name that is not text, and a file where a link would go.
    notice = root / ".claude/rules/harness-packs-own.md"
    latin = root / ".claude/rules" / os.fsdecode(b"espa\xf1a.md")
    text = root / ".claude/skills/gone"
    logo.parent.mkdir()
    for path in (logo, notice, latin):
        path.write_bytes(b"\xff\xfe\x00\x81")
    text.write_text("../../.harness/toolkit/skills/gone")
    _commit(root, env, "own files")
    for path in (logo, notice, latin, text):
        path.unlink()
    before = _git(root, env, "status", "--porcelain").splitlines()
    assert len(before) == 4

    (root / "harness.toml").write_text('[standards]\npacks = ["typescript"]\n')
    out = _link(toolkit, env, root)
    command = next(ln.strip() for ln in out.splitlines() if ln.strip().startswith("git add"))
    subprocess.run(["bash", "-c", command], cwd=root, env=env, check=True)
    left = _git(root, env, "status", "--porcelain").splitlines()
    assert "D  .claude/skills/react" in left and f"D  {NOTICE}" in left
    assert set(before) <= set(left)  # still deleted, and not staged


def test_the_suggested_commit_leaves_out_a_notice_the_project_made_its_own(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _versioned(tmp_path, env, toolkit)
    (root / NOTICE).write_text("mine now\n")  # git still has the generated one

    (root / "harness.toml").write_text('[standards]\npacks = ["typescript"]\n')
    out = _link(toolkit, env, root)
    command = next(ln.strip() for ln in out.splitlines() if ln.strip().startswith("git add"))
    subprocess.run(["bash", "-c", command], cwd=root, env=env, check=True)
    left = _git(root, env, "status", "--porcelain").splitlines()
    assert "D  .claude/skills/react" in left
    assert f" M {NOTICE}" in left
    assert (root / NOTICE).read_text() == "mine now\n"


def test_a_missing_folder_whose_tracked_files_have_names_that_are_not_text(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env)
    (root / ".claude/skills").mkdir(parents=True)
    (root / ".claude/skills" / os.fsdecode(b"A\xf1o")).write_text("own\n")
    _commit(root, env, "own file")
    shutil.rmtree(root / ".claude/skills")

    _link(toolkit, env, root)
    assert _targets(root) == _expected("react")


def test_a_clone_and_a_worktree_make_them_again(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _versioned(tmp_path, env, toolkit)
    clone, worktree = tmp_path / "clone", tmp_path / "wt"
    _git(tmp_path, env, "clone", "-q", str(root), str(clone))
    _git(root, env, "worktree", "add", "-q", str(worktree))
    for copy in (clone, worktree):
        _link(toolkit, env, copy)
        assert (copy / ".claude/skills/react/SKILL.md").is_file()
        assert _git(copy, env, "status", "--porcelain") == ""
        assert _integrity(toolkit, env, copy) == (0, [])


def test_a_worktree_of_a_project_that_excludes_them(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    _git(root, env, "worktree", "add", "-q", str(tmp_path / "wt"))
    _link(toolkit, env, tmp_path / "wt")
    assert _targets(tmp_path / "wt") == _expected("react")
    assert (tmp_path / "wt" / NOTICE).is_file()
    assert _git(tmp_path / "wt", env, "status", "--porcelain") == ""


def test_an_older_toolkit_does_not_delete_a_versioned_skill(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _versioned(tmp_path, env, toolkit)
    shutil.rmtree(toolkit / "skills/docs")
    _link(toolkit, env, root)
    assert (root / ".claude/skills/docs").is_symlink()
    code, lines = _integrity(toolkit, env, root)
    assert code == 0 and len(lines) == 1
    assert "docs" in lines[0] and "git pull" in lines[0]


def test_migrate_links_moves_versioned_absolute_ones(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _versioned(tmp_path, env, toolkit)
    link = root / ".claude/skills/react"
    link.unlink()
    link.symlink_to(toolkit / "packs/react")
    _commit(root, env, "absolute")
    _, lines = _integrity(toolkit, env, root)
    assert len(lines) == 1 and "--migrate-links" in lines[0]
    _link(toolkit, env, root)  # a tracked link is not rewritten there
    assert os.path.isabs(os.readlink(link))
    res = _upgrade(toolkit, env, "migrate-links", root, "--apply", "--yes")
    assert res.returncode == 0, res.stdout + res.stderr
    assert _targets(root) == _expected("react")


def test_migrate_links_writes_only_what_it_announces(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    """In a clone without the anchor, it does not touch the notices nor the leftovers."""
    root = _versioned(tmp_path, env, toolkit)
    (root / "harness.toml").write_text('[standards]\npacks = ["typescript"]\n')
    edited = (root / NOTICE).read_text() + "edited\n"
    (root / NOTICE).write_text(edited)
    (root / ANCHOR).unlink()
    res = _upgrade(toolkit, env, "migrate-links", root, "--apply", "--yes")
    assert res.returncode == 0, res.stdout + res.stderr
    assert (root / ANCHOR).is_symlink() and (root / NOTICE).read_text() == edited
    assert (root / ".claude/skills/react").is_symlink()


# ── make check ───────────────────────────────────────────────────────────────


def test_before_the_first_link_everything_is_missing(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env)
    _, lines = _integrity(toolkit, env, root)
    line = next(ln for ln in lines if ".claude/skills" in ln)
    assert "[WARN]" in line and "missing" in line and "react" in line and "py-style" in line
    assert not [ln for ln in lines if "[FAIL]" in ln]


def _swap(root: Path, name: str, target: str | Path) -> None:
    link = root / ".claude/skills" / name
    link.unlink(missing_ok=True)
    link.symlink_to(target)


def test_a_link_to_another_skill_warns(tmp_path: Path, env: dict[str, str], toolkit: Path) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    _swap(root, "react", "../../.harness/toolkit/packs/typescript")
    code, lines = _integrity(toolkit, env, root)
    assert code == 0 and len(lines) == 1
    assert "[WARN]" in lines[0] and "react" in lines[0] and "make harness-link" in lines[0]


@pytest.mark.parametrize(
    "target", ["../../own", "/mnt/absent/skills/NAME", "../../.harness/toolkit/skills/docs", "/tmp"]
)
@pytest.mark.parametrize("name", ["react", "docs"])
def test_a_link_of_the_project_in_the_place_of_another_is_kept(
    tmp_path: Path, env: dict[str, str], toolkit: Path, name: str, target: str
) -> None:
    """Tracked or not, by hand, by the installer or by the migration."""
    target = target.replace("skills/docs", "skills/implement").replace("NAME", name)
    root = _repo(tmp_path, env)
    link = root / ".claude/skills" / name
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    for _ in ("untracked", "tracked"):
        for cmd in (["link"], ["link", "--installer"], ["migrate-links", "--apply", "--yes"]):
            res = _upgrade(toolkit, env, cmd[0], root, *cmd[1:])
            assert res.returncode == 1 and f".claude/skills/{name}: not a link" in res.stderr
            assert os.readlink(link) == target and not (root / "harness").exists()
        _git(root, env, "add", "-A")


def test_a_link_with_the_path_of_another_toolkit_is_pointed_again(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    _swap(root, "docs", TOOLKIT / "skills/docs")
    _link(toolkit, env, root)
    assert _targets(root) == _expected("react")


OUTSIDE = {
    "written-inside-the-project": "../../docs",
    "another-folder-of-the-toolkit": "../../.harness/toolkit/catalog/react",
    "dots-out-of-packs": "../../.harness/toolkit/packs/../catalog/react",
    "the-packs-folder-itself": "../../.harness/toolkit/packs",
    "absolute": "/tmp",
}


@pytest.mark.parametrize("name", ["react", "extra"])
@pytest.mark.parametrize("target", OUTSIDE.values(), ids=OUTSIDE)
def test_a_link_that_leaves_packs_and_skills_is_refused(
    tmp_path: Path, env: dict[str, str], toolkit: Path, target: str, name: str
) -> None:
    (toolkit / "catalog/react").mkdir(parents=True)
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    _swap(root, name, target)
    code, lines = _integrity(toolkit, env, root)
    assert code == 1 and len(lines) == 1
    assert "[FAIL]" in lines[0] and name in lines[0] and target in lines[0]


def test_a_link_written_inside_that_really_leaves_is_refused(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    (toolkit / "catalog").mkdir()
    shutil.move(toolkit / "packs/react", toolkit / "catalog/react")
    (toolkit / "packs/react").symlink_to("../catalog/react")
    code, lines = _integrity(toolkit, env, root)
    assert code == 1 and any("[FAIL]" in ln and "react" in ln for ln in lines)

    (root / ".claude/skills/react").unlink()
    out = _link(toolkit, env, root)
    assert "[WARN]" in out and "react" in out
    assert not (root / ".claude/skills/react").is_symlink()


@pytest.mark.parametrize("folder", ["packs", "skills"])
def test_a_source_folder_that_is_a_link_to_another_place_gives_nothing(
    tmp_path: Path, env: dict[str, str], toolkit: Path, folder: str
) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    shutil.move(toolkit / folder, tmp_path / "elsewhere")
    (toolkit / folder).symlink_to(tmp_path / "elsewhere")
    code, lines = _integrity(toolkit, env, root)
    name = "react" if folder == "packs" else "docs"
    assert code == 1 and any("[FAIL]" in ln and f"/{name} ->" in ln for ln in lines)


def test_a_link_written_outside_that_ends_inside_is_refused(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    (tmp_path / "hop").symlink_to(toolkit / "packs/react")
    _swap(root, "react", tmp_path / "hop")
    code, lines = _integrity(toolkit, env, root)
    assert code == 1 and "[FAIL]" in lines[0]


def test_without_the_section_such_a_link_only_warns(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    """No project turns red without having chosen its standards."""
    root = _repo(tmp_path, env, None)
    (root / ".claude/skills").mkdir(parents=True)
    _link(toolkit, env, root)
    _swap(root, "extra", "../../docs")
    code, lines = _integrity(toolkit, env, root)
    assert code == 0 and len(lines) == 1 and "[WARN]" in lines[0]


def test_harness_link_never_deletes_a_link_that_is_not_its_own(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env)
    _link(toolkit, env, root)
    _swap(root, "extra", "../../docs")
    out = _link(toolkit, env, root)
    assert os.readlink(root / ".claude/skills/extra") == "../../docs"
    assert "extra" in out


def test_a_pack_never_takes_the_name_of_a_skill(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    index = toolkit / "packs/index.toml"
    index.write_text(INDEX.replace("[react]", "[py-style]"))
    root = _repo(tmp_path, env, '[standards]\npacks = ["py-style"]\n')
    out = _link(toolkit, env, root)
    assert "[WARN]" in out and "'py-style'" in out
    assert _targets(root) == _expected()


# ── who may change them ──────────────────────────────────────────────────────


def test_the_installer_step_creates_but_never_changes(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    """install.sh also runs inside a session (py-init, parallel-start)."""
    root = _repo(tmp_path, env)
    session = {**env, "CLAUDECODE": "1"}
    res = _upgrade(toolkit, session, "link", root, "--installer")
    assert res.returncode == 0, res.stderr
    assert _targets(root) == _expected("react") and (root / NOTICE).is_file()

    old = (root / NOTICE).read_text() + "old\n"
    (root / NOTICE).write_text(old)
    (root / "harness.toml").write_text('[standards]\npacks = ["typescript"]\n')
    res = _upgrade(toolkit, session, "link", root, "--installer")
    assert res.returncode == 0, res.stderr
    assert _targets(root) == _expected("react", "typescript")
    assert (root / NOTICE).read_text() == old

    res = _upgrade(toolkit, session, "link", root)
    assert res.returncode == 1 and "human" in res.stderr


@pytest.fixture
def chosen(project: Project, tmp_path: Path) -> Project:
    """A project with one link per skill, a chosen pack and its notice."""
    installed(project, tmp_path)
    (project.root / ".claude/skills").unlink()
    (project.root / ".claude/skills").mkdir()
    (project.root / ".claude/skills/react").symlink_to(TOOLKIT / "skills/docs")
    project.write(NOTICE, "notice\n")
    project.write(".claude/rules/mine.md", "mine\n")
    return project


def _blocked(res: subprocess.CompletedProcess[str], what: str) -> None:
    assert res.returncode == BLOCKED and HARNESS_MSG in res.stderr, (what, res.stderr)


@pytest.mark.parametrize(
    "rel",
    [
        NOTICE,
        ".claude/rules/harness-packs-new.md",
        "src/../.claude/rules/harness-packs-new.md",
        ".claude/skills/react",
        ".claude/skills/react/SKILL.md",
        ".claude/skills/new/SKILL.md",
    ],
)
def test_claude_cannot_write_links_nor_notices(chosen: Project, rel: str) -> None:
    _blocked(chosen.run("guard_write.sh", write_payload(rel)), rel)
    _blocked(chosen.run("guard_bash.sh", bash_payload(f"echo x > {rel}")), rel)


@pytest.mark.parametrize(
    "cmd",
    [
        f"rm {NOTICE}",
        "rm .claude/rules/*.md",
        "rm .claude/rules/harness-packs-*",
        "rm -r .claude/rules",
        "mv .claude/rules old",
        "cd .claude/rules && rm harness-packs-react.md",
        "cd .claude && rm -r rules",
        f"sed -i s/a/b/ {NOTICE}",
        f"cp README.md {NOTICE}",
        "cp /tmp/harness-packs-react.md .claude/rules/",
        "touch .claude/rules/harness-packs-{a,b}.md",
        f"ln -sf /tmp/x {NOTICE}",
        f"git rm {NOTICE}",
        "find .claude/rules -name '*.md' -delete",
        "rsync -a /tmp/x/ .claude/rules/",
        f"python3 -c \"open('{NOTICE}', 'w')\"",
        "python3 -c \"import os,sys; os.remove('.claude/rules/' + sys.argv[1])\" x",
        f'perl -e \'open(F, ">{NOTICE}"); print F 1; unlink("{NOTICE}")\'',
        "rm .claude/skills/react",
        "ln -sfn /tmp .claude/skills/react",
        "ln -s /tmp .claude/skills/new",
        "mkdir .claude/skills/new",
        "rm -r .claude/skills",
        "make harness-link; rm .claude/skills/*",
    ],
)
def test_claude_cannot_change_them_from_the_shell(chosen: Project, cmd: str) -> None:
    _blocked(chosen.run("guard_bash.sh", bash_payload(cmd)), cmd)


def test_an_alias_of_a_notice_is_the_notice(chosen: Project) -> None:
    (chosen.root / "alias").symlink_to(".claude/rules")
    (chosen.root / "file.md").symlink_to(NOTICE)
    for rel in ("alias/harness-packs-react.md", "alias/harness-packs-new.md", "file.md"):
        _blocked(chosen.run("guard_write.sh", write_payload(rel)), rel)
        _blocked(chosen.run("guard_bash.sh", bash_payload(f"echo x > {rel}")), rel)


@pytest.mark.parametrize(
    "cmd",
    [
        f"cat {NOTICE}",
        "ls -l .claude/rules .claude/skills",
        "echo x > .claude/rules/mine.md",
        "rm .claude/rules/mine.md",
        "cp /etc/hostname .claude/rules/other.md",
        "echo x > docs/harness-packs-notes.md",
    ],
)
def test_reading_them_and_the_other_rules_stay_open(chosen: Project, cmd: str) -> None:
    res = chosen.run("guard_bash.sh", bash_payload(cmd))
    assert res.returncode == 0, (cmd, res.stderr)


def test_without_notices_the_rules_folder_is_the_projects(project: Project, tmp_path: Path) -> None:
    installed(project, tmp_path)
    project.write(".claude/rules/mine.md", "mine\n")
    for cmd in ("rm -r .claude/rules", "mv .claude/rules old", "rsync -a /tmp/x/ .claude/rules/"):
        res = project.run("guard_bash.sh", bash_payload(cmd))
        assert res.returncode == 0, (cmd, res.stderr)


def test_the_settings_of_the_toolkit_deny_them_too() -> None:
    settings = json.loads((TOOLKIT / "settings.json").read_text())
    assert "Edit(/.claude/**)" in settings["permissions"]["deny"]
    assert "./.claude" in settings["sandbox"]["filesystem"]["denyWrite"]


# ── install.sh ───────────────────────────────────────────────────────────────


def _install(toolkit: Path, env: dict[str, str], *args: str | Path) -> str:
    res = subprocess.run(
        ["bash", str(toolkit / "install.sh"), *map(str, args)],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    return res.stdout


@pytest.mark.e2e
def test_a_new_project_with_packs_starts_with_links_and_notices(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = tmp_path / "shop"
    root.mkdir()
    (root / "harness.toml").write_text(CHOSEN)
    _install(toolkit, env, root, "--c", "demo")
    assert _targets(root) == _expected("react")
    assert _git(root, env, "status", "--porcelain") == ""
    tracked = _git(root, env, "ls-files", ".claude").splitlines()
    assert ".claude/skills/react" in tracked and NOTICE in tracked

    clone = tmp_path / "clone"
    _git(tmp_path, env, "clone", "-q", str(root), str(clone))
    _install(toolkit, env, clone, "--link")
    assert _git(clone, env, "status", "--porcelain") == ""
    check = subprocess.run(
        ["make", "-s", "check"], cwd=clone, env=env, text=True, capture_output=True
    )
    assert check.returncode == 0, check.stdout + check.stderr
    assert "packs: react" in check.stdout
    assert not [ln for ln in check.stdout.splitlines() if "WARN" in ln and ".claude/" in ln]


@pytest.mark.e2e
def test_a_new_project_that_ignores_the_rules_is_told(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = tmp_path / "shop"
    root.mkdir()
    (root / "harness.toml").write_text(CHOSEN)
    (root / ".gitignore").write_text(".claude/rules/\n")
    out = _install(toolkit, env, root, "--c", "demo")
    warning = next(ln for ln in out.splitlines() if "git ignores" in ln)
    assert NOTICE in warning and "skills/react" not in warning


@pytest.mark.parametrize("versioned", [True, False])
def test_the_installer_steps_leave_a_rule_of_the_project_out(
    tmp_path: Path, env: dict[str, str], toolkit: Path, versioned: bool
) -> None:
    """It is neither offered for the commit nor hidden from git."""
    root = _sharing(tmp_path, env, ".claude/rules/\n") if versioned else _repo(tmp_path, env)
    (root / ".claude/rules").mkdir(parents=True)
    (root / NOTICE).write_text("private\n")
    res = _upgrade(toolkit, env, "link", root, "--installer")
    assert res.returncode == 0 and "[WARN]" in res.stdout and NOTICE in res.stdout
    for step in ("local-entries", "unshared"):
        out = _upgrade(toolkit, env, step, root).stdout
        assert NOTICE not in out, step
    assert (root / NOTICE).read_text() == "private\n"


@pytest.mark.e2e
def test_installing_where_a_rule_shows_them_fails(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env)
    (root / ".gitignore").write_text("!.claude/rules/*.md\n")
    res = subprocess.run(
        ["bash", str(toolkit / "install.sh"), str(root), "--c", "demo"],
        env=env,
        text=True,
        capture_output=True,
    )
    assert res.returncode == 1 and "git still shows" in res.stderr and NOTICE in res.stderr


@pytest.mark.e2e
def test_installing_into_an_existing_repo_keeps_them_out_of_git(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _repo(tmp_path, env)
    own = root / ".claude/skills/mine/SKILL.md"
    own.parent.mkdir(parents=True)
    own.write_text("mine\n")
    _install(toolkit, env, root, "--lang", "python")
    _install(toolkit, env, root, "--lang", "python")
    assert _targets(root) == _expected("react")
    shown = _git(root, env, "status", "--porcelain", "-uall")
    assert ".claude/skills/react" not in shown and NOTICE not in shown
    assert ".claude/skills/mine/SKILL.md" in shown  # the project's own skill is not hidden
