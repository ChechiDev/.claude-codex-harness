"""Portable harness links (fix/portable-links): every clone, on any machine and login,
works after one command.

The five harness links are versioned RELATIVE to one machine-local anchor,
.harness/toolkit -> <toolkit> (ignored by git): `harness -> .harness/toolkit/lib`,
`.claude/settings.json -> ../.harness/toolkit/settings.json`, ... `link` (install.sh
--link, make harness-link) creates what is local; `migrate-links` (install.sh
--migrate-links, human-only) moves a project whose links were versioned with this
machine's absolute paths to that shape."""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

import pytest
from conftest import AGENT_ENV, TOOLKIT, human_env

UPGRADE = TOOLKIT / "lib" / "_upgrade.py"
ANCHOR = ".harness/toolkit"
RELATIVE = {
    ".claude/agents": "../.harness/toolkit/agents",
    ".claude/codex": "../.harness/toolkit/codex",
    ".claude/skills": "../.harness/toolkit/skills",
    ".claude/settings.json": "../.harness/toolkit/settings.json",
    "harness": ".harness/toolkit/lib",
}
TOOLKIT_DIR = {
    ".claude/agents": "agents",
    ".claude/codex": "codex",
    ".claude/skills": "skills",
    ".claude/settings.json": "settings.json",
    "harness": "lib",
}
IDENTITY = {
    "GIT_AUTHOR_NAME": "dev",
    "GIT_AUTHOR_EMAIL": "dev@example.com",
    "GIT_COMMITTER_NAME": "dev",
    "GIT_COMMITTER_EMAIL": "dev@example.com",
}


def _env(tmp_path: Path, **extra: str) -> dict[str, str]:
    cfg = tmp_path / "empty.gitconfig"
    cfg.touch()
    base = {k: v for k, v in human_env().items() if not k.startswith(("GIT_", "HARNESS_"))}
    return {**base, "GIT_CONFIG_GLOBAL": str(cfg), "GIT_CONFIG_NOSYSTEM": "1", **IDENTITY, **extra}


def _git(root: Path, env: dict[str, str], *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=root, env=env, text=True, capture_output=True)
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


def _upgrade(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["python3", str(UPGRADE), *args], env=env, text=True, capture_output=True, check=False
    )


def _repo(tmp_path: Path, env: dict[str, str], name: str = "proj") -> Path:
    root = tmp_path / name
    root.mkdir()
    (root / "README.md").write_text("x\n")
    _git(root, env, "init", "-q", "-b", "main")
    return root


def _legacy_links(root: Path, toolkit: Path = TOOLKIT) -> None:
    """The pre-fix shape: absolute links into one machine's toolkit."""
    for rel, target in TOOLKIT_DIR.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).symlink_to(toolkit / target)


def _commit(root: Path, env: dict[str, str], msg: str) -> None:
    _git(root, env, "add", "-A")
    _git(root, env, "commit", "-qm", msg)


def _portable_project(tmp_path: Path, env: dict[str, str]) -> Path:
    """A project committed in the new shape (as a fresh install leaves it)."""
    root = _repo(tmp_path, env, "origin")
    for rel, target in RELATIVE.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).symlink_to(target)
    (root / ".gitignore").write_text(f"{ANCHOR}\n")
    _commit(root, env, "root")
    return root


def _assert_linked(root: Path) -> None:
    for rel, target in TOOLKIT_DIR.items():
        assert os.readlink(root / rel) == RELATIVE[rel], rel
        assert (root / rel).resolve() == (TOOLKIT / target).resolve(), rel
    assert (root / ANCHOR).is_symlink()
    assert (root / ANCHOR).resolve() == TOOLKIT.resolve()


def _steps(stdout: str) -> tuple[list[str], list[str]]:
    """The printed commit steps: paths to `git add`, and paths to review (`git add -p`)."""
    written: list[str] = []
    review: list[str] = []
    for line in stdout.splitlines():
        cmd = line.split("#", 1)[0].strip()
        if cmd.startswith("git add -p -- "):
            review += shlex.split(cmd.removeprefix("git add -p -- "))
        elif cmd.startswith("git add -- "):
            written += shlex.split(cmd.removeprefix("git add -- "))
    assert "git commit -m 'chore: portable harness links'" in stdout
    return written, review


def _follow(root: Path, env: dict[str, str], stdout: str) -> None:
    """Follow the printed steps, the review accepting each file whole (as `git add -p`
    can: every review path is tracked, a new one is in the plain `git add`)."""
    written, review = _steps(stdout)
    if written:
        _git(root, env, "add", "--", *written)
    if review:
        tracked = _git(root, env, "ls-files", "--", *review).splitlines()
        assert sorted(set(tracked)) == sorted(set(review)), review
        _git(root, env, "add", "--", *review)
    _git(root, env, "commit", "-qm", "chore: portable harness links")


# ── link: one command per clone ──────────────────────────────────────────────


def test_a_clone_of_a_portable_project_works_after_one_link(tmp_path: Path) -> None:
    env = _env(tmp_path)
    origin = _portable_project(tmp_path, env)
    clone = tmp_path / "elsewhere" / "clone"
    _git(tmp_path, env, "clone", "-q", str(origin), str(clone))
    assert not (clone / "harness/harness.mk").exists()  # dangling until linked

    res = _upgrade(env, "link", str(clone))

    assert res.returncode == 0, res.stdout + res.stderr
    _assert_linked(clone)
    assert (clone / "harness/harness.mk").is_file()
    assert _git(clone, env, "status", "--porcelain", "--ignored=no") == ""


def test_link_is_idempotent(tmp_path: Path) -> None:
    env = _env(tmp_path)
    origin = _portable_project(tmp_path, env)
    assert _upgrade(env, "link", str(origin)).returncode == 0
    res = _upgrade(env, "link", str(origin))
    assert res.returncode == 0, res.stdout + res.stderr
    assert "already linked" in res.stdout
    _assert_linked(origin)


def test_link_creates_untracked_links_and_keeps_them_out_of_git(tmp_path: Path) -> None:
    # A project installed into a repo with history: its links are local, never committed.
    env = _env(tmp_path)
    root = _repo(tmp_path, env)
    _commit(root, env, "history")

    res = _upgrade(env, "link", str(root))

    assert res.returncode == 0, res.stdout + res.stderr
    _assert_linked(root)
    assert _git(root, env, "status", "--porcelain", "-uall") == ""
    assert not (root / ".gitignore").exists()  # a shared ignore file is never touched
    exclude = (root / ".git/info/exclude").read_text().splitlines()
    assert "/.harness/toolkit" in exclude and "/harness" in exclude


def test_link_in_a_monorepo_subdir_excludes_anchored_entries(tmp_path: Path) -> None:
    env = _env(tmp_path)
    mono = _repo(tmp_path, env, "mono")
    (mono / "backend").mkdir()
    (mono / "backend/app.py").write_text("x = 1\n")
    _commit(mono, env, "history")

    res = _upgrade(env, "link", str(mono / "backend"))

    assert res.returncode == 0, res.stdout + res.stderr
    _assert_linked(mono / "backend")
    assert _git(mono, env, "status", "--porcelain", "-uall") == ""
    exclude = (mono / ".git/info/exclude").read_text().splitlines()
    assert "/backend/.harness/toolkit" in exclude


def test_link_repoints_an_untracked_absolute_link(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _repo(tmp_path, env)
    _commit(root, env, "history")
    _legacy_links(root, Path("/nonexistent/toolkit"))  # local, from an older install

    res = _upgrade(env, "link", str(root))

    assert res.returncode == 0, res.stdout + res.stderr
    _assert_linked(root)


def test_link_retargets_an_anchor_left_by_another_toolkit(tmp_path: Path) -> None:
    env = _env(tmp_path)
    origin = _portable_project(tmp_path, env)
    (origin / ANCHOR).parent.mkdir(exist_ok=True)
    (origin / ANCHOR).symlink_to("/nonexistent/old-toolkit")

    res = _upgrade(env, "link", str(origin))

    assert res.returncode == 0, res.stdout + res.stderr
    _assert_linked(origin)


def test_link_never_touches_a_tracked_legacy_link_and_names_the_migration(tmp_path: Path) -> None:
    # A clone (another login) of a project that versions absolute links: broken here.
    env = _env(tmp_path)
    origin = _repo(tmp_path, env, "origin")
    _legacy_links(origin, Path("/home/someone-else/.claude-codex-harness"))
    _commit(origin, env, "root")
    clone = tmp_path / "clone"
    _git(tmp_path, env, "clone", "-q", str(origin), str(clone))

    res = _upgrade(env, "link", str(clone))

    assert res.returncode == 1
    out = res.stdout + res.stderr
    assert "--migrate-links" in out
    assert os.readlink(clone / "harness") == "/home/someone-else/.claude-codex-harness/lib"
    assert (clone / ANCHOR).resolve() == TOOLKIT.resolve()
    assert _git(clone, env, "status", "--porcelain", "-uall") == ""


def test_link_warns_on_a_tracked_legacy_link_that_still_resolves(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _repo(tmp_path, env)
    _legacy_links(root)  # this machine's toolkit: works here, breaks for everyone else
    _commit(root, env, "root")

    res = _upgrade(env, "link", str(root))

    assert res.returncode == 0, res.stdout + res.stderr
    assert "WARN" in res.stdout and "--migrate-links" in res.stdout
    assert os.readlink(root / "harness") == str(TOOLKIT / "lib")


def test_link_refuses_a_real_file_where_a_link_goes(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _repo(tmp_path, env)
    (root / "harness").mkdir()
    (root / "harness/own.txt").write_text("mine\n")

    res = _upgrade(env, "link", str(root))

    assert res.returncode == 1
    assert "harness" in res.stderr and "not a link" in res.stderr
    assert (root / "harness/own.txt").read_text() == "mine\n"
    assert not os.path.lexists(root / ".claude/agents")  # all or nothing


def test_link_refuses_a_linked_harness_dir(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _repo(tmp_path, env)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (root / ".harness").symlink_to(elsewhere)

    res = _upgrade(env, "link", str(root))

    assert res.returncode == 1
    assert ".harness" in res.stderr
    assert list(elsewhere.iterdir()) == []


def test_link_refuses_the_toolkit_itself(tmp_path: Path) -> None:
    res = _upgrade(_env(tmp_path), "link", str(TOOLKIT))
    assert res.returncode == 1
    assert "toolkit" in res.stderr
    assert not os.path.lexists(TOOLKIT / ANCHOR)


# ── migrate-links: absolute versioned links -> the portable shape ────────────


def _legacy_project(tmp_path: Path, env: dict[str, str]) -> Path:
    root = _repo(tmp_path, env)
    _legacy_links(root)
    (root / ".gitignore").write_text(".env\n")
    _commit(root, env, "chore: install harness")
    return root


def test_migrate_links_is_a_dry_run_by_default(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _legacy_project(tmp_path, env)

    res = _upgrade(env, "migrate-links", str(root))

    assert res.returncode == 0, res.stdout + res.stderr
    assert "dry-run" in res.stdout
    assert "harness: " in res.stdout and ".harness/toolkit/lib" in res.stdout
    assert "--migrate-links --apply" in res.stdout
    assert _git(root, env, "status", "--porcelain", "-uall") == ""
    assert not os.path.lexists(root / ANCHOR)


def test_migrate_links_apply_moves_to_the_portable_shape(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _legacy_project(tmp_path, env)

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 0, res.stdout + res.stderr
    _assert_linked(root)
    assert (root / ".gitignore").read_text().splitlines() == [".env", ANCHOR]
    changed = _git(root, env, "diff", "--name-only").splitlines()
    assert sorted(changed) == sorted([*RELATIVE, ".gitignore"])
    assert _git(root, env, "ls-files", "--others", "--exclude-standard") == ""
    assert "git commit" in res.stdout  # the human commits it
    again = _upgrade(env, "migrate-links", str(root))  # applied, not committed yet
    assert again.returncode == 0 and "not committed yet" in again.stdout
    assert (root / ".gitignore").read_text().splitlines() == [".env", ANCHOR]
    _commit(root, env, "chore: portable harness links")
    done = _upgrade(env, "migrate-links", str(root))
    assert done.returncode == 0 and "already portable" in done.stdout


@pytest.mark.parametrize("var", AGENT_ENV)
def test_migrate_links_apply_is_the_humans(tmp_path: Path, var: str) -> None:
    env = _env(tmp_path, **{var: "1"})
    root = _legacy_project(tmp_path, env)

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 1
    assert "agent session" in res.stderr
    assert os.readlink(root / "harness") == str(TOOLKIT / "lib")


def test_migrate_links_refuses_uncommitted_link_changes(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _legacy_project(tmp_path, env)
    (root / ".gitignore").write_text(".env\nlocal-edit\n")

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 1
    assert ".gitignore" in res.stderr and "uncommitted" in res.stderr
    assert os.readlink(root / "harness") == str(TOOLKIT / "lib")


def test_after_the_migration_branches_and_teammates_keep_their_links(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _legacy_project(tmp_path, env)
    _git(root, env, "branch", "feat/open")  # a branch opened before the migration
    assert _upgrade(env, "migrate-links", str(root), "--apply", "--yes").returncode == 0
    _commit(root, env, "chore: portable harness links")
    teammate = tmp_path / "teammate"
    _git(tmp_path, env, "clone", "-q", str(root), str(teammate))

    for branch in ("feat/open", "main", "feat/open"):
        _git(root, env, "switch", "-q", branch)
        assert (root / "harness/harness.mk").is_file(), branch
        assert (root / ".claude/settings.json").is_file(), branch
    _git(root, env, "merge", "-q", "main")
    _assert_linked(root)
    assert _upgrade(env, "link", str(teammate)).returncode == 0
    _assert_linked(teammate)
    assert _git(teammate, env, "status", "--porcelain", "-uall") == ""


def test_migrate_links_has_nothing_to_do_for_local_links(
    tmp_path: Path,
) -> None:
    env = _env(tmp_path)
    root = _repo(tmp_path, env)
    _commit(root, env, "history")
    _legacy_links(root)
    assert _upgrade(env, "link", str(root)).returncode == 0  # local links: no migration needed

    res = _upgrade(env, "migrate-links", str(root))

    assert res.returncode == 0
    assert "already portable" in res.stdout


@pytest.mark.parametrize("cmd", [["link"], ["migrate-links"]])
def test_commands_need_a_project(tmp_path: Path, cmd: list[str]) -> None:
    res = _upgrade(_env(tmp_path), *cmd)
    assert res.returncode == 2


# ── review R1: refusals and edge cases ───────────────────────────────────────


@pytest.mark.parametrize("var", AGENT_ENV)
def test_link_is_the_humans(tmp_path: Path, var: str) -> None:
    env = _env(tmp_path, **{var: "1"})
    origin = _portable_project(tmp_path, env)
    res = _upgrade(env, "link", str(origin))
    assert res.returncode == 1
    assert "agent session" in res.stderr
    assert not os.path.lexists(origin / ANCHOR)


def test_a_tracked_anchor_is_refused(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _legacy_project(tmp_path, env)
    (root / ".harness").mkdir()
    (root / ANCHOR).symlink_to("/home/someone/.claude-codex-harness")
    _commit(root, env, "anchor committed by mistake")
    for cmd in (["link"], ["migrate-links", "--apply", "--yes"]):
        res = _upgrade(env, *cmd, str(root))
        assert res.returncode == 1, cmd
        assert "tracked" in res.stderr and "git rm --cached" in res.stderr, cmd
        assert os.readlink(root / ANCHOR) == "/home/someone/.claude-codex-harness"
        assert os.readlink(root / "harness") == str(TOOLKIT / "lib")


def test_migrate_links_refuses_a_linked_gitignore(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _repo(tmp_path, env)
    _legacy_links(root)
    outside = tmp_path / "outside.gitignore"
    outside.write_text(".env\n")
    (root / ".gitignore").symlink_to(outside)
    _commit(root, env, "root")

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 1
    assert ".gitignore is not a regular file" in res.stderr
    assert outside.read_text() == ".env\n"
    assert os.readlink(root / "harness") == str(TOOLKIT / "lib")


def test_link_fails_when_an_ignore_rule_re_includes_the_anchor(tmp_path: Path) -> None:
    env = _env(tmp_path)
    origin = _portable_project(tmp_path, env)
    (origin / ".gitignore").write_text(f"{ANCHOR}\n!{ANCHOR}\n")
    _commit(origin, env, "negation")

    res = _upgrade(env, "link", str(origin))

    assert res.returncode == 1
    assert "git still shows .harness/toolkit" in res.stderr


def test_migrate_links_refuses_other_staged_work(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _legacy_project(tmp_path, env)
    (root / "README.md").write_text("staged, unrelated\n")
    _git(root, env, "add", "README.md")

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 1
    assert "already staged: README.md" in res.stderr
    assert os.readlink(root / "harness") == str(TOOLKIT / "lib")


def test_following_the_steps_commits_the_migration_alone(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _legacy_project(tmp_path, env)
    (root / "README.md").write_text("unrelated, not staged\n")

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 0, res.stdout + res.stderr
    assert _steps(res.stdout) == ([*RELATIVE, ".gitignore"], [])
    _follow(root, env, res.stdout)
    committed = _git(root, env, "show", "--name-only", "--format=", "HEAD").splitlines()
    assert sorted(committed) == sorted([*RELATIVE, ".gitignore"])
    assert _git(root, env, "diff", "--name-only") == "README.md"


def test_link_never_deletes_a_file_named_like_its_temporary(tmp_path: Path) -> None:
    env = _env(tmp_path)
    origin = _portable_project(tmp_path, env)
    (origin / ".harness").mkdir()
    for name in (".toolkit.link-tmp", ".toolkit.m0a-tmp"):
        (origin / ".harness" / name).write_text("mine\n")
    assert _upgrade(env, "link", str(origin)).returncode == 0
    for name in (".toolkit.link-tmp", ".toolkit.m0a-tmp"):
        assert (origin / ".harness" / name).read_text() == "mine\n"
    left = {p.name for p in (origin / ".harness").iterdir()}
    assert left == {"toolkit", ".toolkit.link-tmp", ".toolkit.m0a-tmp"}  # no temporary left


# ── review R2 ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("var", AGENT_ENV)
def test_the_installer_step_may_create_but_never_retarget_in_an_agent_session(
    tmp_path: Path, var: str
) -> None:
    agent = _env(tmp_path, **{var: "1"})
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    assert _upgrade(agent, "link", str(fresh), "--installer").returncode == 0  # py-init
    _assert_linked(fresh)
    (fresh / ANCHOR).unlink()
    (fresh / ANCHOR).symlink_to("/tmp/some-toolkit-copy")

    res = _upgrade(agent, "link", str(fresh), "--installer")

    assert res.returncode == 1
    assert "agent session" in res.stderr
    assert os.readlink(fresh / ANCHOR) == "/tmp/some-toolkit-copy"


def _old_guard_project(
    tmp_path: Path, env: dict[str, str], toolkit: Path, line: str = "@harness/WORKFLOW.md"
) -> Path:
    """Installed before: the v2 Makefile guard and absolute links into `toolkit`."""
    root = _repo(tmp_path, env)
    _legacy_links(root, toolkit)
    v4 = (TOOLKIT / "templates/_bases/makefile-guard/4").read_text()
    v2 = (TOOLKIT / "templates/_bases/makefile-guard/2").read_text()
    (root / "Makefile").write_text((TOOLKIT / "templates/Makefile").read_text().replace(v4, v2))
    (root / "CLAUDE.md").write_text(f"{line}\n\n# Project\n")
    (root / ".gitignore").write_text(".env\n")
    _commit(root, env, "chore: install harness")
    return root


def test_both_migrations_work_on_a_machine_where_the_old_links_are_broken(
    tmp_path: Path,
) -> None:
    # Another login: links into /home/someone-else, the Makefile guard predates harness-link.
    env = _env(tmp_path)
    root = _old_guard_project(tmp_path, env, Path("/home/someone-else/.claude-codex-harness"))

    first = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert first.returncode == 0, first.stdout + first.stderr
    assert "WARN" in first.stdout and "--migrate" in first.stdout and "together" in first.stdout
    _assert_linked(root)
    second = _upgrade(env, "migrate", str(root), "--apply", "--yes")
    assert second.returncode == 0, second.stdout + second.stderr
    v4 = (TOOLKIT / "templates/_bases/makefile-guard/4").read_text()
    assert v4 in (root / "Makefile").read_text()
    # The printed steps commit both migrations together, nothing left behind.
    written, review = _steps(first.stdout)
    assert "harness" in written and "Makefile" in review
    _follow(root, env, first.stdout)
    assert v4.strip() in _git(root, env, "show", "HEAD:Makefile")
    assert _git(root, env, "cat-file", "blob", "HEAD:harness") == RELATIVE["harness"]
    leftover = _git(root, env, "status", "--porcelain").splitlines()
    assert not [ln for ln in leftover if not ln.endswith(".harness/migrations/")], leftover


def test_migrate_links_also_links_the_untracked_ones(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _repo(tmp_path, env)
    _legacy_links(root, Path("/home/someone-else/.claude-codex-harness"))
    _git(root, env, "add", "harness")  # only one link was ever versioned
    _commit(root, env, "root")

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 0, res.stdout + res.stderr
    _assert_linked(root)


def test_link_stops_when_git_cannot_read_the_index(tmp_path: Path) -> None:
    env = _env(tmp_path)
    origin = _portable_project(tmp_path, env)
    (origin / ".git/index").write_bytes(b"not an index")

    res = _upgrade(env, "link", str(origin))

    assert res.returncode == 1
    assert "git cannot list" in res.stderr
    assert not os.path.lexists(origin / ANCHOR)


@pytest.mark.parametrize("cmd", ["link", "migrate-links"])
def test_commands_never_create_the_project(tmp_path: Path, cmd: str) -> None:
    res = _upgrade(_env(tmp_path), cmd, str(tmp_path / "nowhere"))
    assert res.returncode == 1
    assert not (tmp_path / "nowhere").exists()


# ── review R3 ────────────────────────────────────────────────────────────────


def test_the_guard_note_reads_the_committed_makefile(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _old_guard_project(tmp_path, env, TOOLKIT)
    v4 = (TOOLKIT / "templates/_bases/makefile-guard/4").read_text()
    (root / "Makefile").write_text(v4)  # migrated, not committed

    for args in ([], ["--apply", "--yes"]):
        res = _upgrade(env, "migrate-links", str(root), *args)
        assert res.returncode == 0, args
        assert "migrated here but not committed" in res.stdout, args
    written, review = _steps(res.stdout)
    assert "Makefile" in review and "Makefile" not in written  # a hand edit: reviewed


def test_migrate_links_stops_when_git_status_fails(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _legacy_project(tmp_path, env)
    _git(root, env, "config", "status.showUntrackedFiles", "bogus")

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 1
    assert "git status fails" in res.stderr
    assert os.readlink(root / "harness") == str(TOOLKIT / "lib")


def test_a_git_error_is_not_taken_for_outside_git(tmp_path: Path) -> None:
    env = _env(tmp_path)
    origin = _portable_project(tmp_path, env)
    (origin / ".git/config").write_text("[core\n")  # a broken repo, not "outside git"

    res = _upgrade(env, "link", str(origin))

    assert res.returncode == 1
    assert "git fails here" in res.stderr
    assert not os.path.lexists(origin / ANCHOR)


def test_migrate_links_refuses_a_re_included_anchor(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _legacy_project(tmp_path, env)
    (root / ".gitignore").write_text(f".env\n{ANCHOR}\n!{ANCHOR}\n")
    _commit(root, env, "negation")

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 1
    assert "re-includes" in res.stderr
    assert os.readlink(root / "harness") == str(TOOLKIT / "lib")


# ── review R4 ────────────────────────────────────────────────────────────────


def test_the_guard_note_holds_when_the_makefile_is_deleted(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _old_guard_project(tmp_path, env, TOOLKIT)
    (root / "Makefile").unlink()

    res = _upgrade(env, "migrate-links", str(root))

    assert res.returncode == 0
    assert "committed Makefile lacks" in res.stdout


def test_an_uncommitted_gitignore_rule_does_not_count(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _legacy_project(tmp_path, env)
    (root / ".gitignore").write_text(f".env\n{ANCHOR}\n")  # local edit, not committed

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 1
    assert "uncommitted changes in .gitignore" in res.stderr
    assert os.readlink(root / "harness") == str(TOOLKIT / "lib")


def test_a_wrong_git_dir_is_not_taken_for_outside_git(tmp_path: Path) -> None:
    env = _env(tmp_path, GIT_DIR=str(tmp_path / "nonexistent-git-dir"))
    origin = _portable_project(tmp_path, _env(tmp_path))

    res = _upgrade(env, "link", str(origin))

    assert res.returncode == 1
    assert "git fails here" in res.stderr
    assert not os.path.lexists(origin / ANCHOR)


# ── review R5 ────────────────────────────────────────────────────────────────


def test_a_rerun_before_the_commit_names_what_is_pending(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _legacy_project(tmp_path, env)
    (root / ".gitignore").write_text(f".env\n{ANCHOR}\n")  # the rule already committed
    _commit(root, env, "anchor rule")
    assert _upgrade(env, "migrate-links", str(root), "--apply", "--yes").returncode == 0

    again = _upgrade(env, "migrate-links", str(root))

    assert again.returncode == 0
    assert "not committed yet" in again.stdout and "harness" in again.stdout
    assert ".gitignore" not in again.stdout.split("not committed yet")[1].splitlines()[0]


def test_an_untracked_gitignore_counts_as_uncommitted(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _repo(tmp_path, env)
    _legacy_links(root)
    _commit(root, env, "root, no .gitignore")
    _git(root, env, "config", "status.showUntrackedFiles", "no")
    (root / ".gitignore").write_text("my-own-rules\n")

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 1
    assert "uncommitted changes in .gitignore" in res.stderr
    assert (root / ".gitignore").read_text() == "my-own-rules\n"


# ── review R6 ────────────────────────────────────────────────────────────────


def test_a_removed_committed_rule_counts_as_uncommitted(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _legacy_project(tmp_path, env)
    (root / ".gitignore").write_text(f".env\n{ANCHOR}\n")
    _commit(root, env, "anchor rule")
    (root / ".gitignore").write_text(".env\n")  # removed locally

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 1
    assert "uncommitted changes in .gitignore" in res.stderr


def test_an_untracked_link_is_not_reported_as_pending(tmp_path: Path) -> None:
    env = _env(tmp_path)
    origin = _portable_project(tmp_path, env)
    _git(origin, env, "rm", "-q", "--cached", "harness")  # the human keeps it local

    res = _upgrade(env, "migrate-links", str(origin))

    assert res.returncode == 0
    assert "not committed yet" not in res.stdout


def test_an_ignored_untracked_gitignore_counts_as_uncommitted(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _repo(tmp_path, env)
    _legacy_links(root)
    _commit(root, env, "root, no .gitignore")
    (root / ".git/info/exclude").write_text("/.gitignore\n")
    (root / ".gitignore").write_text("hidden-rules\n")

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 1
    assert "uncommitted changes in .gitignore" in res.stderr


# ── review R7 ────────────────────────────────────────────────────────────────


def test_a_link_moved_earlier_goes_into_the_same_commit(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _legacy_project(tmp_path, env)
    (root / "harness").unlink()
    (root / "harness").symlink_to(RELATIVE["harness"])  # moved by hand, not committed

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 0, res.stdout + res.stderr
    assert "harness" in _steps(res.stdout)[1]  # moved before this run: reviewed
    _follow(root, env, res.stdout)
    assert _git(root, env, "cat-file", "blob", "HEAD:harness") == RELATIVE["harness"]
    assert _git(root, env, "status", "--porcelain") == ""


# ── review R9 ────────────────────────────────────────────────────────────────


def test_a_real_file_at_an_untracked_link_stops_before_any_write(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _repo(tmp_path, env)
    _legacy_links(root)
    _git(root, env, "add", "harness")
    _commit(root, env, "root")
    (root / ".claude/settings.json").unlink()
    (root / ".claude/settings.json").write_text("{}\n")

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 1
    assert ".claude/settings.json" in res.stderr and "not a link" in res.stderr
    assert os.readlink(root / "harness") == str(TOOLKIT / "lib")
    assert not os.path.lexists(root / ANCHOR)


def test_a_rerun_after_both_migrations_commits_both(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _old_guard_project(tmp_path, env, TOOLKIT)
    assert _upgrade(env, "migrate-links", str(root), "--apply", "--yes").returncode == 0
    assert _upgrade(env, "migrate", str(root), "--apply", "--yes").returncode == 0

    again = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert again.returncode == 0, again.stdout + again.stderr
    written, review = _steps(again.stdout)
    assert {"Makefile", "harness"} <= set(review)
    assert ".harness/templates.json" in written  # new since HEAD: `git add -p` would skip it
    _follow(root, env, again.stdout)
    v4 = (TOOLKIT / "templates/_bases/makefile-guard/4").read_text()
    assert v4.strip() in _git(root, env, "show", "HEAD:Makefile")
    done = _upgrade(env, "migrate-links", str(root))
    assert "already portable" in done.stdout


# ── review R10 ───────────────────────────────────────────────────────────────


def test_a_project_edit_to_an_untouched_file_stays_out_of_the_commit(tmp_path: Path) -> None:
    env = _env(tmp_path)
    # Its import is the current one: the migration leaves CLAUDE.md alone.
    root = _old_guard_project(tmp_path, env, TOOLKIT, "@.harness/WORKFLOW.md")
    assert _upgrade(env, "migrate-links", str(root), "--apply", "--yes").returncode == 0
    assert _upgrade(env, "migrate", str(root), "--apply", "--yes").returncode == 0
    with (root / "CLAUDE.md").open("a") as fh:
        fh.write("\nmy own unrelated edit\n")

    again = _upgrade(env, "migrate-links", str(root))

    written, review = _steps(again.stdout)
    assert "Makefile" in review and "CLAUDE.md" not in written + review


def test_a_file_named_claude_is_refused_up_front(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _repo(tmp_path, env)
    (root / "harness").symlink_to(TOOLKIT / "lib")
    (root / ".claude").write_text("not a dir\n")
    _commit(root, env, "root")

    res = _upgrade(env, "migrate-links", str(root), "--apply", "--yes")

    assert res.returncode == 1
    assert ".claude is not a directory" in res.stderr
    assert os.readlink(root / "harness") == str(TOOLKIT / "lib")


def test_apply_on_a_fresh_portable_clone_links_it(tmp_path: Path) -> None:
    env = _env(tmp_path)
    origin = _portable_project(tmp_path, env)
    clone = tmp_path / "clone"
    _git(tmp_path, env, "clone", "-q", str(origin), str(clone))

    res = _upgrade(env, "migrate-links", str(clone), "--apply", "--yes")

    assert res.returncode == 0, res.stdout + res.stderr
    _assert_linked(clone)
    assert _git(clone, env, "status", "--porcelain", "-uall") == ""


def test_a_later_edit_to_a_migrated_makefile_goes_to_review(tmp_path: Path) -> None:
    env = _env(tmp_path)
    root = _old_guard_project(tmp_path, env, TOOLKIT)
    assert _upgrade(env, "migrate-links", str(root), "--apply", "--yes").returncode == 0
    assert _upgrade(env, "migrate", str(root), "--apply", "--yes").returncode == 0
    with (root / "Makefile").open("a") as fh:
        fh.write("\nmine:\n\ttrue\n")

    again = _upgrade(env, "migrate-links", str(root))

    written, review = _steps(again.stdout)
    assert "Makefile" in review and ".harness/templates.json" in written


# ── review R13 ───────────────────────────────────────────────────────────────


def test_staged_work_elsewhere_in_a_monorepo_is_refused(tmp_path: Path) -> None:
    env = _env(tmp_path)
    mono = _repo(tmp_path, env, "mono")
    _legacy_links(mono / "backend")
    (mono / "frontend").mkdir()
    (mono / "frontend/app.js").write_text("x\n")
    _commit(mono, env, "history")
    (mono / "frontend/app.js").write_text("y\n")
    _git(mono, env, "add", "frontend/app.js")

    res = _upgrade(env, "migrate-links", str(mono / "backend"), "--apply", "--yes")

    assert res.returncode == 1
    assert "already staged: frontend/app.js" in res.stderr


def test_a_monorepo_rerun_names_paths_from_the_project(tmp_path: Path) -> None:
    env = _env(tmp_path)
    mono = _repo(tmp_path, env, "mono")
    backend = mono / "backend"
    backend.mkdir()
    (tmp_path / "src").mkdir()
    old = _old_guard_project(tmp_path / "src", env, TOOLKIT)
    for item in old.iterdir():
        if item.name != ".git":
            item.rename(backend / item.name)
    _commit(mono, env, "history")
    assert _upgrade(env, "migrate-links", str(backend), "--apply", "--yes").returncode == 0
    assert _upgrade(env, "migrate", str(backend), "--apply", "--yes").returncode == 0

    again = _upgrade(env, "migrate-links", str(backend))

    written, review = _steps(again.stdout)
    assert "Makefile" in review and ".harness/templates.json" in written
    assert not [rel for rel in written + review if rel.startswith("backend/")]
    _follow(backend, env, again.stdout)
    v4 = (TOOLKIT / "templates/_bases/makefile-guard/4").read_text()
    assert v4.strip() in _git(mono, env, "show", "HEAD:backend/Makefile")
