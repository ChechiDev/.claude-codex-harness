"""From one link to all the skills to one link each, and back (Track 2, A4).

A project installed before it chose its packs has `.claude/skills` as a single link.
`install.sh <project> --migrate-skills` turns it into the folder of a project that chose
them at the start: the human's alone, with the plan first, whole or not at all, and
`--undo` leaves the project as it was. Its links stay where they were: in git or out of it.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

import pytest
import test_skill_links as world
from conftest import TOOLKIT, Project, bash_payload
from i3a_helpers import BLOCKED, installed
from test_skill_links import CHOSEN, NOTICE

SINGLE = "../.harness/toolkit/skills"
APPLY = ("--apply", "--yes")
Snapshot = tuple[dict[str, str], str, str]

toolkit = world.toolkit
env = world.env


@pytest.fixture(params=["versioned", "excluded"])
def root(
    request: pytest.FixtureRequest, tmp_path: Path, env: dict[str, str], toolkit: Path
) -> Path:
    return _project(tmp_path, env, toolkit, versioned=request.param == "versioned")


def _project(
    tmp_path: Path, env: dict[str, str], toolkit: Path, *, versioned: bool, toml: str = CHOSEN
) -> Path:
    """Installed with the single link; then its human chooses the packs."""
    root = world._repo(tmp_path, env, None)
    if versioned:
        (root / ".gitignore").write_text(f"{world.ANCHOR}\n")
        (root / ".claude").mkdir()
        for rel, target in {**world.OTHER_LINKS, ".claude/skills": SINGLE}.items():
            (root / rel).symlink_to(target)
        world._commit(root, env, "links")
    world._link(toolkit, env, root)
    assert os.readlink(root / ".claude/skills") == SINGLE
    assert world._git(root, env, "status", "--porcelain") == ""
    (root / "harness.toml").write_text(toml)
    return root


def _is_versioned(root: Path, env: dict[str, str]) -> bool:
    return world._git(root, env, "ls-files", "harness") != ""


def _run(
    toolkit: Path, env: dict[str, str], root: Path, *args: str
) -> subprocess.CompletedProcess[str]:
    """What install.sh --migrate-skills runs (the e2e tests run that)."""
    step = "undo" if "--undo" in args else "convert"
    flags = [arg for arg in args if arg != "--undo"]
    res = subprocess.run(
        ["python3", str(toolkit / "lib/_migrate_skills.py"), step, str(root), *flags],
        env=env,
        text=True,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
    )
    assert "Traceback" not in res.stderr, res.stderr
    return res


def _ok(toolkit: Path, env: dict[str, str], root: Path, *args: str) -> str:
    res = _run(toolkit, env, root, *args)
    assert res.returncode == 0, res.stdout + res.stderr
    return res.stdout


def _snapshot(root: Path, env: dict[str, str]) -> Snapshot:
    """Every file, folder and link of the project and its info/exclude; the index; and what
    git shows, ignored files too."""
    found: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if rel.startswith(".git/") and rel != ".git/info/exclude":
            continue
        if path.is_symlink():
            found[rel] = f"-> {os.readlink(path)}"
        else:
            found[rel] = "dir" if path.is_dir() else path.read_bytes().hex()
    status = world._git(root, env, "status", "--porcelain", "--ignored", "-uall")
    return found, world._git(root, env, "ls-files", "-s"), status


def _seen(root: Path) -> dict[str, Path]:
    """The skills Claude finds in the project, and the file each one really is."""
    folder = root / ".claude/skills"
    files = [*folder.glob("*/SKILL.md"), *folder.glob("*/*/SKILL.md")]
    return {path.relative_to(folder).as_posix(): path.resolve() for path in files}


def _commit_as_told(root: Path, env: dict[str, str], out: str) -> None:
    """Run the `git add` the command prints, with harness.toml, and commit."""
    line = next(ln for ln in out.splitlines() if ln.strip().startswith("git add"))
    world._git(root, env, *shlex.split(line)[1:])
    world._git(root, env, "add", "harness.toml")
    world._git(root, env, "commit", "-qm", "as told")


# ── there ────────────────────────────────────────────────────────────────────


def test_it_shows_the_plan_and_writes_nothing(
    root: Path, env: dict[str, str], toolkit: Path
) -> None:
    before = _snapshot(root, env)
    out = _ok(toolkit, env, root)
    assert _snapshot(root, env) == before
    for name in (*world.SKILLS, "react", NOTICE, "--migrate-skills --apply", "dry-run"):
        assert name in out, name
    assert out.splitlines()[0] in _ok(toolkit, env, root, *APPLY)  # also with nobody to ask


def test_it_gives_one_link_each_and_no_skill_is_lost(
    root: Path, env: dict[str, str], toolkit: Path
) -> None:
    before = _seen(root)
    assert "py-style/SKILL.md" in before and "github/branch/SKILL.md" in before
    out = _ok(toolkit, env, root, *APPLY)
    assert world._targets(root) == world._expected("react")
    after = _seen(root)
    assert {rel: after.get(rel) for rel in before} == before
    assert set(after) - set(before) == {"react/SKILL.md"}
    assert (root / ".claude/skills/py-style/assets/pyproject.toml").is_file()
    assert (root / NOTICE).is_file()
    assert "--undo" in out
    assert world._integrity(toolkit, env, root) == (0, [])
    assert [p.name for p in (root / ".claude").glob("*skills*")] == ["skills"]


def test_its_links_stay_in_git_or_out_of_it(root: Path, env: dict[str, str], toolkit: Path) -> None:
    out = _ok(toolkit, env, root, *APPLY)
    if _is_versioned(root, env):
        _commit_as_told(root, env, out)
        tracked = world._git(root, env, "ls-files", ".claude").splitlines()
        assert ".claude/skills/react" in tracked and NOTICE in tracked
        assert ".claude/skills" not in tracked
        assert world._git(root, env, "status", "--porcelain") == ""
    else:
        assert "git add" not in out
        assert world._git(root, env, "status", "--porcelain", "-uall") == "?? harness.toml"


def test_harness_link_then_keeps_it_up_to_date(
    root: Path, env: dict[str, str], toolkit: Path
) -> None:
    _ok(toolkit, env, root, *APPLY)
    (root / "harness.toml").write_text('[standards]\npacks = ["typescript"]\n')
    world._link(toolkit, env, root)
    assert world._targets(root) == world._expected("typescript")
    assert world._integrity(toolkit, env, root) == (0, [])


def test_a_second_run_changes_nothing(root: Path, env: dict[str, str], toolkit: Path) -> None:
    _ok(toolkit, env, root, *APPLY)
    before = _snapshot(root, env)
    assert "already" in _ok(toolkit, env, root, *APPLY)
    assert _snapshot(root, env) == before


# ── and back ─────────────────────────────────────────────────────────────────


def test_there_and_back_leaves_no_difference(
    root: Path, env: dict[str, str], toolkit: Path
) -> None:
    before = _snapshot(root, env)
    _ok(toolkit, env, root, *APPLY)
    converted = _snapshot(root, env)
    assert converted != before
    plan = _ok(toolkit, env, root, "--undo")
    assert _snapshot(root, env) == converted
    assert "react" in plan and "--undo --apply" in plan
    out = _ok(toolkit, env, root, "--undo", *APPLY)
    assert _snapshot(root, env) == before
    assert "git add" not in out  # as in HEAD: nothing to commit
    assert "already" in _ok(toolkit, env, root, "--undo", *APPLY)


def test_the_rules_and_notices_of_the_project_stay_through_both(
    root: Path, env: dict[str, str], toolkit: Path
) -> None:
    rules = root / ".claude/rules"
    rules.mkdir()
    (rules / "mine.md").write_text("mine\n")
    (rules / "harness-packs-typescript.md").write_text("mine too\n")
    before = _snapshot(root, env)
    _ok(toolkit, env, root, *APPLY)
    _ok(toolkit, env, root, "--undo", *APPLY)
    assert _snapshot(root, env) == before


def test_back_after_the_commit_and_a_change_of_packs(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _project(tmp_path, env, toolkit, versioned=True)
    before = world._git(root, env, "ls-files", "-s", ".claude")
    _commit_as_told(root, env, _ok(toolkit, env, root, *APPLY))
    (root / "harness.toml").write_text('[standards]\npacks = ["typescript"]\n')
    world._link(toolkit, env, root)  # its notice is not committed: git add would not know it
    _commit_as_told(root, env, _ok(toolkit, env, root, "--undo", *APPLY))
    assert world._git(root, env, "ls-files", "-s", ".claude") == before
    assert world._git(root, env, "status", "--porcelain") == ""


def test_in_a_folder_of_a_bigger_repository(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    top = world._repo(tmp_path, env, None)
    root = top / "apps/shop"
    root.mkdir(parents=True)
    (root / "harness.toml").write_text(CHOSEN)
    world._commit(top, env, "shop")
    (root / ".claude").mkdir()
    (root / ".claude/skills").symlink_to(SINGLE)
    world._link(toolkit, env, root)
    before = _snapshot(top, env)
    _ok(toolkit, env, root, *APPLY)
    assert world._git(top, env, "status", "--porcelain") == ""
    assert world._integrity(toolkit, env, root) == (0, [])
    _ok(toolkit, env, root, "--undo", *APPLY)
    assert _snapshot(top, env) == before


def test_going_back_leaves_the_exclude_entries_that_were_there(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    """Before or after its own, which are the only ones it takes away."""
    root = _project(tmp_path, env, toolkit, versioned=False)
    with (root / ".git/info/exclude").open("a") as exclude:
        exclude.write(f"/{NOTICE}\n/.claude/skills/react\n")
    (root / "harness.toml").write_text('[standards]\npacks = ["react", "typescript"]\n')
    before = _snapshot(root, env)
    _ok(toolkit, env, root, *APPLY)
    assert _snapshot(root, env)[0][".git/info/exclude"] != before[0][".git/info/exclude"]
    after = "/.claude/rules/harness-packs-private.md.bak\n/.claude/skills/mine\n"
    text = (root / ".git/info/exclude").read_text()
    (root / ".git/info/exclude").write_text(text + after)
    _ok(toolkit, env, root, "--undo", *APPLY)
    text = (root / ".git/info/exclude").read_text()
    assert text.endswith(after)
    (root / ".git/info/exclude").write_text(text.removesuffix(after))
    assert _snapshot(root, env) == before


@pytest.mark.parametrize("pack", ["react", "typescript"])
def test_going_back_leaves_the_block_an_earlier_time_had_to_leave(
    tmp_path: Path, env: dict[str, str], toolkit: Path, pack: str
) -> None:
    root = _project(tmp_path, env, toolkit, versioned=False)
    world._git(root, env, "worktree", "add", "-q", str(tmp_path / "wt"))
    _ok(toolkit, env, root, *APPLY)
    _ok(toolkit, env, root, "--undo", *APPLY)  # the entries stay for the other worktree
    world._git(root, env, "worktree", "remove", str(tmp_path / "wt"))
    (root / "harness.toml").write_text(f'[standards]\npacks = ["{pack}"]\n')
    before = _snapshot(root, env)
    assert NOTICE in (root / ".git/info/exclude").read_text()
    _ok(toolkit, env, root, *APPLY)
    _ok(toolkit, env, root, "--undo", *APPLY)
    assert _snapshot(root, env) == before


def test_a_skills_folder_without_links_of_the_harness_is_not_replaced(
    root: Path, env: dict[str, str], toolkit: Path
) -> None:
    (root / ".claude/skills").unlink()
    (root / ".claude/skills").mkdir()
    res = _run(toolkit, env, root, "--undo", *APPLY)
    assert res.returncode == 1 and (root / ".claude/skills").is_dir()


@pytest.mark.parametrize("kind", ["skill", "link", "file"])
def test_it_does_not_go_back_over_what_the_project_added(
    root: Path, env: dict[str, str], toolkit: Path, kind: str
) -> None:
    _ok(toolkit, env, root, *APPLY)
    own = root / ".claude/skills/mine"
    if kind == "skill":
        own.mkdir()
        (own / "SKILL.md").write_text("mine\n")
    elif kind == "link":
        own.symlink_to("../../docs")
    else:
        own.write_text("mine\n")
    before = _snapshot(root, env)
    res = _run(toolkit, env, root, "--undo", *APPLY)
    assert res.returncode == 1 and ".claude/skills/mine" in res.stderr
    assert _snapshot(root, env) == before


# ── whole or not at all ──────────────────────────────────────────────────────

FAILURES = {
    "making the new one": "m._new_folder = m._new_link = boom",
    "the second rename": "calls = []\nreal = os.rename\n"
    "def twice(a, b):\n    calls.append(a)\n    boom() if len(calls) == 2 else real(a, b)\n"
    "os.rename = twice",
    "the notices": "m._set_notices = boom",
    "reading what there is": "m._content = boom",
    "what follows them": "real = m._set_notices\n"
    "def after(*a):\n    real(*a)\n    boom()\n"
    "m._set_notices = after",
    "a Ctrl-C": "real = m._set_notices\n"
    "def after(*a):\n    real(*a)\n    raise KeyboardInterrupt\n"
    "m._set_notices = after",
}


def _broken(toolkit: Path, env: dict[str, str], failure: str, *args: str | Path) -> int:
    """The command with one of its steps failing."""
    code = (
        "import os, sys\nsys.path.insert(0, sys.argv[1])\nimport _migrate_skills as m\n"
        "def boom(*a, **k): raise OSError('no space left')\n"
        f"{failure}\nsys.exit(m.main(sys.argv[2:]))\n"
    )
    res = subprocess.run(
        ["python3", "-c", code, str(toolkit / "lib"), *map(str, args)],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert "Ctrl-C" in failure or "KeyboardInterrupt" in failure or "no space" in res.stderr
    return res.returncode


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES)
def test_a_failure_there_or_back_leaves_it_as_it_was(
    root: Path, env: dict[str, str], toolkit: Path, failure: str
) -> None:
    before = _snapshot(root, env)
    assert _broken(toolkit, env, failure, "convert", root, *APPLY) != 0
    assert _snapshot(root, env) == before
    _ok(toolkit, env, root, *APPLY)
    converted = _snapshot(root, env)
    assert _broken(toolkit, env, failure, "undo", root, *APPLY) != 0
    assert _snapshot(root, env) == converted


def test_a_failure_after_writing_the_exclude_file_puts_it_back(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _project(tmp_path, env, toolkit, versioned=False)
    failure = "real = m._set_exclude\ndef after(*a):\n    real(*a)\n    boom()\n"
    failure += "m._set_exclude = after"
    test_a_failure_there_or_back_leaves_it_as_it_was(root, env, toolkit, failure)


def test_a_link_that_would_not_give_the_same_skill_stops_it(
    root: Path, env: dict[str, str], toolkit: Path
) -> None:
    """What it made is read before it takes the place of the single link."""
    before = _snapshot(root, env)
    wrong = (
        "real = m._make_links\n"
        "def swap(folder, links):\n"
        "    real(folder, {**links, '.claude/skills/py-style': 'skills/docs'})\n"
        "m._make_links = swap\n# no space"
    )
    code = f"import sys\nsys.path.insert(0, sys.argv[1])\nimport _migrate_skills as m\n{wrong}\n"
    res = subprocess.run(
        ["python3", "-c", f"{code}sys.exit(m.main(sys.argv[2:]))", str(toolkit / "lib")]
        + ["convert", str(root), *APPLY],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 1 and "py-style" in res.stderr, res.stderr
    assert _snapshot(root, env) == before


# ── when it does not apply ───────────────────────────────────────────────────


def _refused(toolkit: Path, env: dict[str, str], root: Path, *says: str) -> None:
    before = _snapshot(root, env)
    for args in ((), APPLY):
        res = _run(toolkit, env, root, *args)
        assert res.returncode == 1, res.stdout
        for text in says:
            assert text in res.stderr, res.stderr
    assert _snapshot(root, env) == before


@pytest.mark.parametrize("toml", ["", "[standards]\npacks = []\n", "[review]\nmax_rounds = 2\n"])
def test_without_packs_nothing_changes(
    root: Path, env: dict[str, str], toolkit: Path, toml: str
) -> None:
    (root / "harness.toml").write_text(toml)
    before = _snapshot(root, env)
    assert "no packs" in _ok(toolkit, env, root, *APPLY)
    assert _snapshot(root, env) == before


@pytest.mark.parametrize(
    ("toml", "says"),
    [
        ('[standards]\npacks = ["raect"]\n', "raect"),
        ('[standards]\npacks = ["react", "nope"]\n', "nope"),
        ("[standards]\npack = 1\n", "standards"),
    ],
)
def test_a_wrong_selection_stops_it(
    root: Path, env: dict[str, str], toolkit: Path, toml: str, says: str
) -> None:
    (root / "harness.toml").write_text(toml)
    _refused(toolkit, env, root, says)


def test_a_skill_that_would_be_lost_stops_it(
    root: Path, env: dict[str, str], toolkit: Path, tmp_path: Path
) -> None:
    """No link is made to what leads outside the toolkit, but the single one shows it."""
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere/SKILL.md").write_text("x\n")
    (toolkit / "skills/extra").symlink_to(tmp_path / "elsewhere")
    _refused(toolkit, env, root, "extra")


def test_a_file_of_the_project_in_the_place_of_a_notice_stops_it(
    root: Path, env: dict[str, str], toolkit: Path
) -> None:
    (root / ".claude/rules").mkdir()
    (root / NOTICE).write_text("mine\n")
    _refused(toolkit, env, root, NOTICE)


@pytest.mark.parametrize("pack", ["react", "typescript"])
def test_a_notice_from_before_stops_it(
    root: Path, env: dict[str, str], toolkit: Path, pack: str
) -> None:
    """Going back could not tell it from its own."""
    (root / "harness.toml").write_text(f'[standards]\npacks = ["{pack}"]\n')
    _ok(toolkit, env, root, *APPLY)
    rel = f".claude/rules/harness-packs-{pack}.md"
    text = (root / rel).read_text()
    _ok(toolkit, env, root, "--undo", *APPLY)
    (root / rel).parent.mkdir()
    (root / rel).write_text(text)
    (root / "harness.toml").write_text(CHOSEN)
    _refused(toolkit, env, root, rel, "delete it")


def test_a_linked_rules_folder_stops_it(
    root: Path, env: dict[str, str], toolkit: Path, tmp_path: Path
) -> None:
    (tmp_path / "rules").mkdir()
    (root / ".claude/rules").symlink_to(tmp_path / "rules")
    _refused(toolkit, env, root, ".claude/rules")


def test_a_link_with_the_path_of_one_machine_is_made_portable_first(
    root: Path, env: dict[str, str], toolkit: Path
) -> None:
    (root / ".claude/skills").unlink()
    (root / ".claude/skills").symlink_to(toolkit / "skills")
    fix = "--migrate-links" if _is_versioned(root, env) else "make harness-link"
    _refused(toolkit, env, root, fix)


def test_a_missing_link_is_not_made(root: Path, env: dict[str, str], toolkit: Path) -> None:
    (root / ".claude/skills").unlink()
    _refused(toolkit, env, root, ".claude/skills")
    res = _run(toolkit, env, root, "--undo", *APPLY)
    assert res.returncode == 1 and not os.path.lexists(root / ".claude/skills")


def test_an_exclude_file_of_another_place_is_not_written(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _project(tmp_path, env, toolkit, versioned=False)
    exclude = root / ".git/info/exclude"
    exclude.rename(tmp_path / "shared")
    exclude.symlink_to(tmp_path / "shared")
    text = (tmp_path / "shared").read_text()
    _refused(toolkit, env, root, "exclude")
    assert (tmp_path / "shared").read_text() == text


@pytest.mark.parametrize("out", [(".claude/skills",), (".claude/agents", ".claude/codex")])
def test_links_partly_in_git_are_refused(
    tmp_path: Path, env: dict[str, str], toolkit: Path, out: tuple[str, ...]
) -> None:
    root = _project(tmp_path, env, toolkit, versioned=True)
    world._git(root, env, "rm", "-q", "--cached", *out)
    world._git(root, env, "commit", "-qm", "only these out")
    _refused(toolkit, env, root, "git tracks only some")


def test_going_back_with_links_partly_in_git_is_refused(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _project(tmp_path, env, toolkit, versioned=True)
    _commit_as_told(root, env, _ok(toolkit, env, root, *APPLY))
    world._git(root, env, "rm", "-q", "--cached", *world.OTHER_LINKS)
    before = _snapshot(root, env)
    res = _run(toolkit, env, root, "--undo", *APPLY)
    assert res.returncode == 1 and "git tracks only some" in res.stderr
    assert _snapshot(root, env) == before


@pytest.mark.parametrize(
    ("change", "says"),
    [
        (["rm", "-q", "--cached", "harness"], "git tracks only some"),
        (["add", "-f", world.ANCHOR], "is tracked by git"),
    ],
)
def test_a_change_in_git_while_it_asks_stops_going_back(
    tmp_path: Path, env: dict[str, str], toolkit: Path, change: list[str], says: str
) -> None:
    root = _project(tmp_path, env, toolkit, versioned=True)
    _commit_as_told(root, env, _ok(toolkit, env, root, *APPLY))
    code = (
        "import subprocess, sys\nsys.path.insert(0, sys.argv[1])\nimport _migrate_skills as m\n"
        "def meanwhile(*a):\n"
        f"    subprocess.run(['git', '-C', sys.argv[3], *{change!r}])\n"
        "m._upgrade._confirm = meanwhile\nsys.exit(m.main(sys.argv[2:]))\n"
    )
    res = subprocess.run(
        ["python3", "-c", code, str(toolkit / "lib"), "undo", str(root), "--apply"],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 1 and says in res.stderr, res.stderr
    assert world._targets(root) == world._expected("react")


@pytest.mark.parametrize("step", ["convert", "undo"])
def test_what_appears_while_it_asks_is_not_overwritten(
    root: Path, env: dict[str, str], toolkit: Path, step: str
) -> None:
    own = root / (NOTICE if step == "convert" else ".claude/skills/mine")
    if step == "undo":
        _ok(toolkit, env, root, *APPLY)
    code = (
        "import sys\nfrom pathlib import Path\nsys.path.insert(0, sys.argv[1])\n"
        "import _migrate_skills as m\n"
        "def meanwhile(*a):\n    own = Path(sys.argv[2])\n"
        "    own.parent.mkdir(exist_ok=True)\n    own.write_text('mine')\n"
        "m._upgrade._confirm = meanwhile\nsys.exit(m.main(sys.argv[3:]))\n"
    )
    res = subprocess.run(
        ["python3", "-c", code, str(toolkit / "lib"), str(own), step, str(root), "--apply"],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert res.returncode == 1 and "Traceback" not in res.stderr, res.stderr
    assert own.read_text() == "mine"
    assert (root / ".claude/skills").is_symlink() is (step == "convert")


def test_a_rule_that_would_show_the_notice_stops_it(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _project(tmp_path, env, toolkit, versioned=False)
    (root / ".gitignore").write_text("!.claude/rules/*.md\n")
    before = _snapshot(root, env)
    res = _run(toolkit, env, root, *APPLY)
    assert res.returncode == 1 and NOTICE in res.stderr
    assert _snapshot(root, env) == before


# ── other clones and worktrees ───────────────────────────────────────────────


def test_clones_and_worktrees_get_it_from_git(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _project(tmp_path, env, toolkit, versioned=True)
    old = tmp_path / "old"  # a clone from before the change
    world._git(tmp_path, env, "clone", "-q", str(root), str(old))
    world._link(toolkit, env, old)
    _commit_as_told(root, env, _ok(toolkit, env, root, *APPLY))
    world._git(old, env, "pull", "-q")
    new, worktree = tmp_path / "new", tmp_path / "wt"
    world._git(tmp_path, env, "clone", "-q", str(root), str(new))
    world._git(root, env, "worktree", "add", "-q", str(worktree))
    for copy in (old, new, worktree):
        world._link(toolkit, env, copy)
        assert _seen(copy) == _seen(root)
        assert world._git(copy, env, "status", "--porcelain") == ""
        assert world._integrity(toolkit, env, copy) == (0, [])


def test_an_open_branch_merges_the_change(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    root = _project(tmp_path, env, toolkit, versioned=True)
    world._git(root, env, "branch", "open")
    _commit_as_told(root, env, _ok(toolkit, env, root, *APPLY))
    world._git(root, env, "switch", "-q", "open")
    assert os.readlink(root / ".claude/skills") == SINGLE
    (root / "README.md").write_text("more\n")
    world._commit(root, env, "work")
    world._git(root, env, "merge", "-q", "--no-edit", "main")
    assert world._targets(root) == world._expected("react")
    assert world._git(root, env, "status", "--porcelain") == ""


def test_worktrees_that_share_the_exclude_file_do_not_see_each_other(
    tmp_path: Path, env: dict[str, str], toolkit: Path
) -> None:
    """info/exclude is one for all of them: neither step shows a link of another one."""
    root = _project(tmp_path, env, toolkit, versioned=False)
    world._commit(root, env, "packs")
    before_link, new = tmp_path / "before", tmp_path / "new"
    world._git(root, env, "worktree", "add", "-q", str(before_link))
    (before_link / ".claude").mkdir()
    (before_link / ".claude/skills").symlink_to(SINGLE)
    world._link(toolkit, env, before_link)

    def clean() -> bool:
        copies = [copy for copy in (root, before_link, new) if copy.exists()]
        return all(world._git(copy, env, "status", "--porcelain") == "" for copy in copies)

    _ok(toolkit, env, root, *APPLY)
    assert clean() and os.readlink(before_link / ".claude/skills") == SINGLE
    world._git(root, env, "worktree", "add", "-q", str(new))
    world._link(toolkit, env, new)
    assert world._targets(new) == world._expected("react") and clean()
    _ok(toolkit, env, before_link, *APPLY)
    assert world._targets(before_link) == world._expected("react") and clean()
    _ok(toolkit, env, root, "--undo", *APPLY)
    assert world._targets(new) == world._expected("react") and clean()


# ── who runs it, and who says so ─────────────────────────────────────────────


@pytest.mark.parametrize("undo", [(), ("--undo",)])
def test_only_the_human_applies_it(
    root: Path, env: dict[str, str], toolkit: Path, undo: tuple[str, ...]
) -> None:
    if undo:
        _ok(toolkit, env, root, *APPLY)
    before = _snapshot(root, env)
    res = _run(toolkit, {**env, "CLAUDECODE": "1"}, root, *undo, *APPLY)
    assert res.returncode == 1 and "human" in res.stderr
    res = _run(toolkit, env, root, *undo, "--apply")
    assert res.returncode == 1 and "--yes" in res.stderr  # nobody to ask
    assert _snapshot(root, env) == before


@pytest.mark.parametrize(
    "cmd",
    [
        f"bash {TOOLKIT}/install.sh . --migrate-skills",
        "bash /tmp/copy/install.sh . --migrate-skills --apply --yes",
        f"{TOOLKIT}/install.sh . --migrate-skills --undo --apply --yes",
        "python3 harness/_migrate_skills.py convert . --apply --yes",
        "python3 harness/_migrate_skills.py undo . --apply --yes",
        "python3 harness/_migrate_skills.py --apply --yes convert .",
    ],
)
def test_claude_cannot_run_it(project: Project, tmp_path: Path, cmd: str) -> None:
    installed(project, tmp_path)
    res = project.run("guard_bash.sh", bash_payload(cmd))
    assert res.returncode == BLOCKED, (cmd, res.stderr)


def test_check_and_harness_link_say_the_command(
    root: Path, env: dict[str, str], toolkit: Path
) -> None:
    code, lines = world._integrity(toolkit, env, root)
    assert code == 0 and len(lines) == 1
    out = world._link(toolkit, env, root)
    for text in (lines[0], out):
        assert "[WARN]" in text and "react" in text and "--migrate-skills" in text
    assert os.readlink(root / ".claude/skills") == SINGLE


@pytest.mark.parametrize("toml", ["", "[standards]\npacks = []\n", "[broken\n"])
def test_without_packs_harness_link_says_nothing_of_it(
    root: Path, env: dict[str, str], toolkit: Path, toml: str
) -> None:
    (root / "harness.toml").write_text(toml)
    assert "--migrate-skills" not in world._link(toolkit, env, root)


@pytest.mark.e2e
@pytest.mark.parametrize(
    "args",
    [
        ("--migrate-skills", "--link"),
        ("--migrate-skills", "--migrate"),
        ("--migrate-skills", "--force"),
        ("--migrate-skills", "--rollback", "x"),
        ("--undo",),
        ("--migrate-links", "--undo"),
    ],
)
def test_it_takes_no_other_option(
    tmp_path: Path, env: dict[str, str], args: tuple[str, ...]
) -> None:
    (tmp_path / "proj").mkdir()
    cmd = ["bash", str(TOOLKIT / "install.sh"), str(tmp_path / "proj"), *args]
    assert subprocess.run(cmd, env=env, capture_output=True).returncode == 2
    assert list((tmp_path / "proj").iterdir()) == []


@pytest.mark.e2e
def test_it_never_creates_the_project_dir(tmp_path: Path, env: dict[str, str]) -> None:
    cmd = ["bash", str(TOOLKIT / "install.sh"), str(tmp_path / "nowhere"), "--migrate-skills"]
    assert subprocess.run(cmd, env=env, capture_output=True).returncode == 2
    assert not (tmp_path / "nowhere").exists()


# ── a whole project ──────────────────────────────────────────────────────────


@pytest.mark.e2e
@pytest.mark.parametrize("versioned", [True, False])
def test_make_check_of_an_installed_project_there_and_back(
    tmp_path: Path, env: dict[str, str], toolkit: Path, versioned: bool
) -> None:
    root = tmp_path / "shop"
    if not versioned:  # with history, install.sh keeps its links out of git
        root = world._repo(tmp_path, env, None)
    subprocess.run(
        ["bash", str(toolkit / "install.sh"), str(root), "--c", "demo"],
        env=env,
        check=versioned,  # with history its own files are not committed: check is red
        capture_output=True,
    )
    world._git(root, env, "add", "-A")
    if world._git(root, env, "status", "--porcelain"):
        world._git(root, env, "commit", "-qm", "harness")
    assert _is_versioned(root, env) is versioned

    def check() -> list[str]:
        res = subprocess.run(
            ["make", "-s", "check"], cwd=root, env=env, text=True, capture_output=True
        )
        assert res.returncode == 0, res.stdout + res.stderr
        return res.stdout.splitlines()

    def install_sh(*args: str) -> str:
        cmd = ["bash", str(toolkit / "install.sh"), str(root), "--migrate-skills", *args]
        res = subprocess.run(cmd, env=env, text=True, capture_output=True)
        assert res.returncode == 0, res.stdout + res.stderr
        return res.stdout

    start = world._git(root, env, "rev-parse", "HEAD")
    before = check()
    (root / "harness.toml").write_text(CHOSEN)
    assert "dry-run" in install_sh() and os.readlink(root / ".claude/skills") == SINGLE
    out = install_sh(*APPLY)
    if versioned:
        _commit_as_told(root, env, out)
    else:
        world._commit(root, env, "packs")
    lines = check()
    assert not [ln for ln in lines if "WARN" in ln and ".claude/" in ln]
    assert any("packs: react" in ln for ln in lines)

    out = install_sh("--undo", *APPLY)
    if versioned:
        _commit_as_told(root, env, out)
    (root / "harness.toml").unlink()
    world._commit(root, env, "no packs")
    assert world._git(root, env, "diff", start, "HEAD") == ""
    world._git(root, env, "reset", "-q", "--soft", start)  # check reports those commits
    assert check() == before
