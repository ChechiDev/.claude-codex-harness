"""The guards between the two lines of a pair (parallel design, steps 8b and 8d), run as the
hooks run them: another worktree of the clone is read-only for Claude, and only the harness
writes the refs, the claims and the ledger of the pair. Without a pair nothing changes."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Iterator
from pathlib import Path

import _parallel_ledger as ledger
import _parallel_registry as registry
import _shell
import pytest
from _parallel_ledger import Record
from conftest import DECLARED, TOOLKIT, Project, bash_payload, write_payload

BLOCKED = 2
OTHER = "another worktree"
RECORDS = "only the harness writes"
ATTEMPTS = tuple(f"{n * 8}-{n * 4}-{n * 4}-{n * 4}-{n * 12}" for n in "12")
FIRST = Record("1.3", "1.5", "feat/1.3-a", ATTEMPTS[0], ())
SECOND = Record("1.5", "1.3", "feat/1.5-b", ATTEMPTS[1], ())


def git(cwd: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return res.stdout.strip()


def pair_up(root: Path) -> None:
    """What this clone keeps of a live pair: its copy of the registry of origin."""
    git(root, "update-ref", registry.CACHE, "HEAD")


@pytest.fixture
def alone(project: Project, tmp_path: Path) -> Project:
    """A project with origin and a second worktree, `../b`, but no pair."""
    root = project.root
    project.write("docs/notes.md", "n\n")
    project.write("run.sh", "echo hi\n")
    project.commit_all("docs")
    git(tmp_path, "init", "-q", "--bare", "origin.git")
    git(root, "remote", "add", "origin", str(tmp_path / "origin.git"))
    git(root, "push", "-q", "origin", "main")
    git(root, "worktree", "add", "-q", "-b", "feat/1.5-b", str(tmp_path / "b"))
    return project


@pytest.fixture
def pair(alone: Project) -> Project:
    pair_up(alone.root)
    return alone


@pytest.fixture
def claimed(alone: Project) -> Project:
    """No pair, but this clone started a task: its claim is in origin."""
    git(alone.root, "update-ref", "refs/harness/claim/task-1.1", "HEAD")
    return alone


@pytest.fixture
def linked(pair: Project, tmp_path: Path) -> Project:
    """The same pair seen from the linked worktree: the other one is the main checkout."""
    root = tmp_path / "b"
    (root / "harness").symlink_to(TOOLKIT / "lib")
    return Project(root)


def bash(project: Project, cmd: str) -> subprocess.CompletedProcess[str]:
    return project.run("guard_bash.sh", bash_payload(cmd.replace("@B", str(other(project)))))


def write(project: Project, path: str | Path) -> subprocess.CompletedProcess[str]:
    return project.run("guard_write.sh", write_payload(path))


def other(project: Project) -> Path:
    return project.root.parent / ("b" if project.root.name == "proj" else "proj")


def refused(res: subprocess.CompletedProcess[str], why: str) -> None:
    assert res.returncode == BLOCKED, (res.args, res.stdout)
    assert why in res.stderr, res.stderr
    assert "guard error" not in res.stderr


def allowed(res: subprocess.CompletedProcess[str]) -> None:
    assert res.returncode == 0, res.stderr


# ── 8b: another worktree is read-only ─────────────────────────────────────────


@pytest.mark.parametrize(
    "path",
    [
        f"@B/{DECLARED}",
        "@B/docs/plan/PLAN.md",
        "@B/new/deep/file.txt",
        f"../b/{DECLARED}",
        "docs/../../b/docs/notes.md",
        "../proj/../b/docs/notes.md",
    ],
)
def test_write_tool_in_the_other_worktree(pair: Project, path: str) -> None:
    refused(write(pair, path.replace("@B", str(other(pair)))), OTHER)


def test_write_tool_through_symlinks(pair: Project) -> None:
    (pair.root / "dir").symlink_to(other(pair))
    (pair.root / "file.md").symlink_to(other(pair) / "docs/notes.md")
    (other(pair) / "back.md").symlink_to(pair.root / "docs/notes.md")
    refused(write(pair, "dir/docs/notes.md"), OTHER)
    refused(write(pair, "file.md"), OTHER)
    refused(write(pair, "../b/back.md"), OTHER)


def test_write_tool_in_the_git_dir_of_the_other_worktree(pair: Project) -> None:
    refused(write(pair, ".git/worktrees/b/HEAD"), OTHER)


WRITES = (
    # the cases of par1
    "echo x > @B/src/demo/a.py",
    "echo x > ../b/docs/notes.md",
    "cd @B && git checkout -- .",
    "git -C @B commit -m x",
    # writes, deletes and moves, by every spelling
    "echo x >> ./../b/docs/notes.md",
    "echo x > docs/../../b/new.md",
    "echo x | tee ../b/docs/notes.md",
    "sed -i s/a/b/ ../b/docs/notes.md",
    "rm ../b/docs/notes.md",
    "rm -rf ../b",
    "rm -rf ../b/",
    "rm -rf ../{b,zz}",
    "rm -rf ../b/docs/*",
    "mv ../b/docs/notes.md docs/",
    "mv docs/notes.md ../b/docs/",
    "cp docs/notes.md ../b/docs/",
    "cp -r docs ../b",
    "cp -t ../b docs/notes.md",
    "rsync -a docs/ ../b/docs/",
    "ln -s docs/notes.md ../b/link.md",
    "ln -s ../b peer && echo hi > peer/x",
    "ln -s ../../b docs/peer && echo x > docs/peer/new.md",
    "ln -s ../../b docs && echo x > docs/b/new.md",
    "ln -sfn @B peer; cd peer && make check",
    "bash <<'EOF'\ncd ../b\nmake check\nEOF",
    "sh -s <<EOF\necho x > ../b/x\nEOF",
    "bash <<< 'touch ../b/x'",
    "ln ../b/docs/notes.md docs/same.md",
    "cp -l ../b/docs/notes.md docs/same.md",
    "touch ../b/x",
    "mkdir ../b/x",
    "chmod +x ../b/run.sh",
    "dd if=/dev/zero of=../b/x count=1",
    "truncate -s0 ../b/docs/notes.md",
    "find ../b -name '*.md' -delete",
    "find ../b -name '*.md' -exec rm {} +",
    "find docs -name '*.md' -exec cp {} ../b/ ;",
    "find ../b -fprint ../b/x",
    "ls ../b/docs/*.md | xargs rm",
    "find ../b/docs -name '*.md' -print0 | xargs -0 sed -i 's/old/new/g'",
    "ls ../b/docs/*.md | xargs prettier --write",
    "uv run --directory ../b sed -i 's/old/new/' docs/notes.md",
    "uv run --directory=../b touch x",
    "uv run --directory ../b pytest",
    "uv run --directory ../b git status",
    "~/.local/bin/uv run --directory ../b touch x",
    "uv --directory ../b run git status",
    "env -C . uv run --directory ../b touch x",
    "cd - && make check",
    "cd -; touch x",
    "git -C ../b clean -fd -enode_modules",
    "env -C docs uv run --directory ../../b touch x",
    'cd ../b && cd /tmp && git -C "$OLDPWD" add -A',
    'cd ../b; false && cd /tmp; touch "$OLDPWD/x"',
    "uv --offline --directory=../b run --with x touch x",
    "git diff --quiet && cd docs; cd ../b && make check",
    "cd /tmp | cat; cd ../b && touch x",
    "uv run --project ../b python -m json.tool feature_list.json",
    "cd ../b && uv run python --version",
    "cd ../b && cd .. | cat; touch x",
    "ls docs | xargs -I{} cp docs/{} ../b/",
    "python3 -c \"open('../b/x', 'w').write('x')\"",
    "python3 -c \"import os; os.chdir('../b'); open('x', 'w')\"",
    "python3 -c \"import subprocess; subprocess.run(['make'], cwd='../b')\"",
    "perl -e \"open(F, '>../b/x')\"",
    "awk '{print > \"../b/x\"}' docs/notes.md",
    "sort -o ../b/x docs/notes.md",
    "tar -C ../b -xf /tmp/x.tar",
    "unzip /tmp/x.zip -d../b",
    # variables, subshells, nested shells and compound commands
    "D=../b; echo x > $D/x",
    "D=../b && rm -rf \"$D/docs\"",
    "cd .. && echo x > b/x",
    "cd ../b; echo x > x",
    "cd -P ../b && echo x > x",
    "cd -- ../b && echo x > x",
    "cd docs && cd ../../b && touch x",
    "pushd ../b && touch x",
    "(cd ../b && touch x)",
    "cd ../b && (cd ../proj); touch x",
    "cd ../b; false && cd ../proj; touch x",
    "(cd ../b; (cd docs; ls); touch x)",
    "cd ../b; (cd docs; ls); touch x",
    "(cd ../b; case $X in a) make;; esac)",
    "(ls; echo ')'; cd ../b; make)",
    "bash -c 'cd ../b && touch x'",
    "bash -c 'echo x > ../b/x'",
    "eval 'rm ../b/docs/notes.md'",
    "echo $(rm ../b/docs/notes.md)",
    "if true; then rm ../b/docs/notes.md; fi",
    "for f in ../b/docs/*; do rm $f; done",
    "for f in ../b/docs/*; do echo x > \"$f\"; done",
    "true && { touch ../b/x; }",
    "! touch ../b/x",
    "f() { touch \"$1\"; }; f ../b/x",
    "W=$(git worktree list | tail -1 | cut -d' ' -f1); rm -rf $W/docs",
    "rm -rf ../$NAME",
    "env -C ../b touch x",
    # running things there
    "cd ../b && make check",
    "cd ../b && ./run.sh",
    "cd ../b && uv run pytest",
    "cd ../b && python3 -c 'print(1)'",
    "cd ../b && ./harness/review_with_codex.sh code 1.5.1",
    "make -C ../b check",
    "make -C../b check",
    "make --directory=../b check",
    "bash ../b/run.sh",
    "../b/run.sh",
    ". ../b/run.sh",
    "source @B/run.sh",
    "uv run --project ../b pytest",
    "env -C ../b make",
    "npm --prefix ../b install",
    "pytest ../b/tests",
    "ruff format ../b/src",
    "python3 tools/x.py ../b/docs",
    "CLAUDE_PROJECT_DIR=../b ./harness/review_with_codex.sh plan 1.5.1",
    "bash @T/install.sh ../b",
    "watch 'touch ../b/x'",
    "bash <<EOF\ncd ../b && make\nEOF",
    "echo 'touch ../b/x' | bash",
    "cat ../b/run.sh | sh",
    "python3 - <<EOF\nimport os\nos.chdir('../b')\nEOF",
    "echo \"open('../b/x', 'w')\" | python3",
    "python3 x.py --out=../b/x",
    "trap 'touch ../b/x' EXIT",
    "sed 'w ../b/x' docs/notes.md",
    "uniq docs/notes.md ../b/x",
    "python3 -m json.tool feature_list.json ../b/x",
    # git on it
    "git -C ../b checkout -- .",
    "git -C .. -C b checkout -- .",
    "git -C ../b add -A",
    "git -C ../b reset --hard",
    "git -C ../b stash",
    "git -C ../b switch main",
    "git -C ../b merge main",
    "git -C ../b fetch",
    "git -C ../b branch -D main",
    "git -C ../b config user.name x",
    "git -C ../b push origin HEAD",
    "git --git-dir=../b/.git add -A",
    "git --git-dir ../b/.git --work-tree ../b reset --hard",
    "git --git-dir=.git/worktrees/b reset --hard",
    "git --work-tree=../b checkout HEAD",
    "GIT_DIR=../b/.git git add -A",
    "GIT_DIR=.git/worktrees/b git reset --hard",
    "GIT_WORK_TREE=../b git reset --hard",
    "export GIT_DIR=../b/.git; git reset --hard",
    "D=../b; git -C $D reset --hard",
    "for w in ../b; do git -C $w reset --hard; done",
    "if true; then git -C ../b reset --hard; fi",
    "git worktree remove ../b",
    "git worktree remove --force b",
    "git worktree move ../b ../c",
    "git worktree lock ../b",
    "git worktree prune",
    "git update-ref refs/heads/feat/1.5-b HEAD~1",
    "git diff --output=../b/x",
    "git archive -o ../b/x.tar HEAD",
    "git -C docs diff --output=../../b/x",
    "pushd ../b && git diff --output=changes.patch && popd",
    "echo '{}' | python3 -m json.tool - ../b/x",
    "sort docs/notes.md | uniq - ../b/x",
    "curl -fsSLo ../b/x https://example.com",
    "pushd ../b && sort -o x docs/notes.md",
    "cd ../b && git format-patch -1",
    "sort docs/notes.md -uo ../b/x",
    "uniq -f 1 docs/notes.md ../b/x",
    "python3 -m json.tool --indent 2 feature_list.json ../b/x",
    "git -C docs format-patch -1 -o ../../b",
    "git -C docs mv notes.md ../../b/x",
    "echo x > \"$(pwd)/../b/x\"",
    "echo x > `pwd`/../b/x",
    "git -C \"$(pwd)/../b\" add .",
    "make -C \"$(git rev-parse --show-toplevel)/../b\"",
    "D=$(pwd)/../b && touch $D/x",
    "cd ../b && cd docs && cd - && touch x",
    "cd ../b; cd ../nowhere; touch x",
    "cd ../b && ls && cd ../proj; touch x",
    "cd ../b || cd ../proj; make",
    "chmod -R u+w ..",
    "chown --recursive me ..",
    "ruff format ..",
    "uv run ruff check --fix ..",
    "black ..",
    "git -C ../b log --output=x",
    # its git dir
    "echo x > .git/worktrees/b/HEAD",
    "rm -rf .git/worktrees/b",
    "rm -rf .git/worktrees",
    "cd .git/worktrees/b && rm index",
)  # fmt: skip


@pytest.mark.parametrize("cmd", WRITES)
def test_bash_never_changes_the_other_worktree(pair: Project, cmd: str) -> None:
    res = bash(pair, cmd.replace("@T", str(TOOLKIT)))
    assert res.returncode == BLOCKED, (cmd, res.stdout)
    assert "guard error" not in res.stderr


@pytest.mark.parametrize(
    "cmd",
    [
        "echo x > @B/src/demo/a.py",
        "cd @B && git checkout -- .",
        "make -C ../b check",
        "git -C ../b add -A",
        "cd ../b && make check",
        "D=$(cat x); cp docs/notes.md $D; ls ../b",
    ],
)
def test_the_refusal_says_why_and_what_to_do(pair: Project, cmd: str) -> None:
    res = bash(pair, cmd)
    refused(res, OTHER)
    assert "Work in this worktree" in res.stderr


READS = (
    "cat ../b/docs/notes.md",
    "ls -la @B",
    "grep -rn x ../b/src",
    "rg x ../b",
    "head -5 ../b/docs/notes.md | sort",
    "sed -n 1,5p ../b/docs/notes.md",
    "awk '$1 > 5 {print $1}' ../b/docs/notes.md",
    "diff docs/notes.md ../b/docs/notes.md",
    "diff docs/notes.md ../b/docs/notes.md > /tmp/par8bd.diff",
    "cp ../b/docs/notes.md docs/copy.md",
    "cp -r ../b/docs /tmp/par8bd-docs",
    "find ../b -name '*.md'",
    "find ../b -name '*.md' -exec grep -l x {} +",
    "find ../b -name '*.md' | xargs grep x",
    "find ../b -name '*.md' | xargs sed -n 1p",
    "awk '{print ($1 > limit)}' ../b/docs/notes.md",
    "awk '{print ((a+b) > c), $1}' ../b/docs/notes.md",
    "cd ../b && ls && cat docs/notes.md",
    "cd ../b && git log --oneline -3",
    "cd ../b && git status --short | wc -l",
    "(cd ../b && git diff main)",
    "cd ../b && git status && cd - && make check",
    "cd - && git status",
    "cd - && ls",
    'cd ../b && git status && cd "$OLDPWD" && make check',
    "git -C ../b config -f .gitmodules submodule.foo.url",
    "git -C ../b config --file .gitmodules --list",
    "git -C ../b clean -ndx",
    "git -C ../b clean --dry-run docs",
    "cd ../b && git log -3 | head -2 && cd ../proj && touch docs/x",
    "cd ../b; git status; cd ../proj; make check",
    "cd ../b\ngit status\ncd -\nmake check",
    "git -C ../b diff --output=/tmp/par8bd.diff",
    "git -C ../b format-patch -1 --stdout",
    "sort ../b/docs/notes.md -o /tmp/par8bd.txt",
    "uniq -f 1 ../b/docs/notes.md",
    "uniq ../b/docs/notes.md docs/uniq.md",
    "python3 -m json.tool --indent 2 ../b/feature_list.json /tmp/par8bd.json",
    "git -C ../b archive -o /tmp/par8bd.tar HEAD",
    "(cd ../b && git status) && make check",
    "(cd ../b && git status); touch docs/x",
    "(cd ../b && git log -1 > /tmp/par8bd.log)\nuv run pytest -q",
    "((1 + 1)); (cd ../b; ls) | sort > docs/list.txt",
    "for f in ../b/docs/*; do cat \"$f\"; done",
    "if grep -q x ../b/docs/notes.md; then echo yes; fi",
    "D=../b; cat $D/docs/notes.md",
    "git -C ../b log -3",
    "git -C ../b status",
    "git -C ../b diff HEAD",
    "git -C ../b show HEAD:docs/notes.md",
    "git -C ../b branch --show-current",
    "git -C ../b branch -a",
    "git -C ../b config --get user.name",
    "git -C ../b stash list",
    "git -C ../b rev-parse HEAD",
    "GIT_DIR=../b/.git git log -1",
    "git --git-dir=../b/.git log -1",
    "cd ../b && sort docs/notes.md | uniq -c",
    "cat ../b/feature_list.json | python3 -m json.tool",
    "python3 -m json.tool ../b/feature_list.json",
    "cat ../b/feature_list.json | python3 -c 'import sys; print(len(sys.stdin.read()))'",
    "git -C ../b config --global --get user.name",
    "git -C ../b remote -v",
    "git -C ../b reflog",
    "sed -n -e 's/we/us/p' ../b/docs/notes.md",
    "git worktree list",
    "git diff main feat/1.5-b",
    "git -C ../b diff --ours -- docs/notes.md",
    "python3 -c \"print(open('../b/docs/notes.md').read())\"",
    "cat .git/worktrees/b/HEAD",
)  # fmt: skip


@pytest.mark.parametrize("cmd", READS)
def test_reading_the_other_worktree_is_allowed(pair: Project, cmd: str) -> None:
    allowed(bash(pair, cmd))


OWN = (
    "cd - && git status && cd @O && make check",
    "echo x > docs/new.md",
    "echo x > @O/docs/new.md",
    "cd docs && touch x",
    "cd .. && ls",
    "mkdir -p docs/x && cp docs/notes.md docs/x/",
    "make check",
    "make parallel-check L=1.3",
    "make parallel-start T=1.5 FOR=bea",
    "make parallel-join T=1.5",
    "make parallel-update SHOW=1",
    "make parallel-release",
    "uv run pytest -q",
    "git add -A",
    "git switch -c feat/x",
    "git fetch origin",
    "git worktree add ../c -b feat/c",
    "echo x > /tmp/par8bd.txt",
    "rm -f ../elsewhere.txt",
    "./harness/session_launch.sh 1.5.1 --worktree ../b",
    "bash ./run.sh",
    "./harness/review_with_codex.sh code 1.1.1",
    "if true; then touch docs/x; fi",
)


@pytest.mark.parametrize("cmd", OWN)
def test_work_in_its_own_worktree_is_as_before(pair: Project, cmd: str) -> None:
    allowed(bash(pair, cmd.replace("@O", str(pair.root))))


def test_a_symlink_into_the_other_worktree(pair: Project) -> None:
    (pair.root / "dir").symlink_to(other(pair))
    (pair.root / "file.md").symlink_to(other(pair) / "docs/notes.md")
    for cmd in (
        "echo x > dir/x",
        "echo x > file.md",
        "rm -rf dir/docs",
        "cd dir && touch x",
        "git -C dir add -A",
        "make -C dir",
        "dir/run.sh",
    ):
        refused(bash(pair, cmd), OTHER)
    allowed(bash(pair, "cat file.md dir/docs/notes.md"))


def test_an_ancestor_of_the_other_worktree(pair: Project, tmp_path: Path) -> None:
    git(pair.root, "worktree", "add", "-q", "-b", "feat/9.9-z", str(tmp_path / "far/deep/z"))
    refused(bash(pair, "rm -rf ../far"), OTHER)
    refused(bash(pair, "mv ../far/deep ../moved"), OTHER)
    refused(bash(pair, "rm -rf ../far/*"), OTHER)
    allowed(bash(pair, "ls ../far"))
    allowed(bash(pair, "touch ../far/x"))


def test_a_worktree_inside_this_one(pair: Project) -> None:
    git(pair.root, "worktree", "add", "-q", "-b", "feat/9.9-z", ".wt/z")
    refused(write(pair, ".wt/z/docs/notes.md"), OTHER)
    refused(bash(pair, "rm -rf .wt"), OTHER)
    refused(bash(pair, "cd .wt/z && make"), OTHER)
    allowed(write(pair, "docs/notes.md"))
    allowed(bash(pair, "echo x > docs/notes.md"))


@pytest.mark.parametrize(
    "cmd",
    [
        "echo x > ../proj/docs/notes.md",
        "echo x > ../proj/.git/HEAD",
        "git -C ../proj checkout -- .",
        "git --git-dir=../proj/.git reset --hard",
        "cd ../proj && make check",
        "rm -rf ../proj",
        "rm -rf ../proj/.git/worktrees",
    ],
)
def test_from_the_linked_worktree_the_main_checkout_is_the_other(linked: Project, cmd: str) -> None:
    refused(bash(linked, cmd), OTHER)
    refused(write(linked, "../proj/docs/notes.md"), OTHER)


def test_the_linked_worktree_works_in_itself(linked: Project) -> None:
    allowed(write(linked, "docs/notes.md"))
    for cmd in ("echo x > docs/x.md", "git add -A", "make check", "git -C ../proj log -1"):
        allowed(bash(linked, cmd))


def test_a_script_of_the_project_that_acts_on_the_other_worktree(pair: Project) -> None:
    pair.write("sync.sh", "#!/bin/sh\ncd ../b && make check\n")
    refused(bash(pair, "bash sync.sh"), OTHER)
    refused(bash(pair, "sh ./sync.sh"), OTHER)


# ── 8d: the refs, the claims and the ledger ───────────────────────────────────


NAMED = (
    "git update-ref refs/harness/parallel HEAD",
    "git update-ref -d refs/harness/cache/parallel",
    "git update-ref -d refs/harness/claim/task-1.3",
    "git update-ref -d refs/tags/claim/task-1.3",
    "git update-ref --stdin <<< 'delete refs/harness/cache/parallel'",
    "echo 'delete refs/harness/cache/parallel' | git update-ref --stdin",
    "git symbolic-ref refs/harness/parallel refs/heads/main",
    "git push origin :refs/harness/parallel",
    "git push origin --delete refs/harness/parallel",
    "git push origin -d refs/harness/parallel",
    "git push --force origin HEAD:refs/harness/parallel",
    "git push origin +HEAD:refs/harness/parallel",
    "git push origin harness/parallel",
    "git push origin :harness/parallel",
    "git push origin 'refs/harness/*:refs/harness/*'",
    "git push origin :refs/tags/claim/task-1.3",
    "git push origin --delete claim/ISS-9",
    "git push origin tag claim/ISS-9",
    "git push @U :refs/harness/parallel",
    "git -C . push origin :refs/harness/parallel",
    "git -C docs push origin :refs/harness/parallel",
    "GIT_DIR=.git git push origin :refs/harness/parallel",
    "git --git-dir=.git update-ref -d refs/harness/parallel",
    "cd docs && git push origin :refs/harness/parallel",
    "make lint; git push origin :refs/harness/parallel",
    "if true; then git push origin :refs/harness/parallel; fi",
    "bash -c 'git push origin :refs/harness/parallel'",
    "R=refs/harness/parallel; git push origin :$R",
    "for r in refs/harness/parallel; do git push origin :$r; done",
    "echo refs/harness/parallel | xargs git update-ref -d",
    "echo refs/harness/parallel | xargs git push origin --delete",
    "git -c alias.p='push origin :refs/harness/parallel' p",
    "git fetch origin +refs/heads/main:refs/harness/cache/parallel",
    "git pull origin +refs/heads/main:refs/harness/cache/parallel",
    "git send-pack origin :refs/harness/parallel",
    "git tag claim/ISS-9",
    "git tag -d claim/task-1.3",
    "git config remote.origin.push +refs/heads/main:refs/harness/parallel",
    "git -c remote.origin.push=+HEAD:refs/harness/parallel push",
    "gh api -X DELETE repos/o/r/git/refs/harness/parallel",
    "gh api repos/o/r/git/refs -f ref=refs/harness/parallel -f sha=abc",
    "curl -X DELETE https://api.github.com/repos/o/r/git/refs/harness/parallel",
    "python3 -c \"import os; os.system('git push origin :refs/harness/parallel')\"",
    "watch git push origin :refs/harness/parallel",
    "rm -rf .git/refs/harness",
    "rm .git/refs/harness/cache/parallel",
    "rm -rf .git/refs",
    "echo x > .git/refs/harness/parallel",
    "rm .git/refs/tags/claim/ISS-9",
    "python3 -c \"import _parallel_registry as r; r.update('1.3', 'x', None)\"",
    "python3 harness/_parallel_publish.py drop 1.3 none",
    "git show HEAD --output=progress/parallel.json",
    "git show HEAD --output progress/parallel.json",
    "git -C docs diff --output=../progress/parallel.json",
    "git archive -o .git/harness-parallel-1.3 HEAD",
    "git archive -o.git/harness-claim-task-1.3 HEAD",
    "sort -o progress/parallel.json docs/notes.md",
    "prettier --write progress/parallel.json",
    "python3 -m json.tool feature_list.json progress/parallel.json",
    "echo '[]' | python3 -m json.tool - progress/parallel.json",
    "curl -o progress/parallel.json https://example.com/data",
    "yq -i '.foo = 1' progress/parallel.json",
    "uv run --directory progress sed -i 's/old/new/' parallel.json",
    "git checkout main progress/parallel.json",
    "git checkout-index -f progress/parallel.json",
    "uv --offline run git push --mirror origin",
    "env UV_NO_SYNC=1 uv --offline run git push --mirror origin",
    "env UV_NO_SYNC=1 uv --offline run touch progress/parallel.json",
    "uv export -o progress/parallel.json",
    "uv export --project docs -o progress/parallel.json",
    "uv export --directory progress -o parallel.json",
    "uv pip compile requirements.in -o progress/parallel.json",
    "uv run --upgrade-package requests git push --mirror origin",
    "uv run -P requests git push --mirror origin",
    "uv run --offline -P requests git push --mirror origin",
    "uv run --with x -P requests --quiet git push --mirror origin",
    "cp -l progress/parallel.json /tmp/foo && echo x > /tmp/foo",
    "cp --link progress/parallel.json /tmp/foo",
    "ln progress/parallel.json /tmp/foo && echo x > /tmp/foo",
    "ln -s ../progress/parallel.json docs/foo && echo x > docs/foo",
    "uv --color never run git push --mirror origin",
    "vim -es -c '%s/old/new/g' -c wq progress/parallel.json",
    "ed -s progress/parallel.json",
    "git config -f progress/parallel.json a.b c",
    "git -C progress checkout-index -f -- parallel.json",
    "git checkout main -- progress/parallel.json",
    "bash <<'EOF'\ngit push --mirror origin\nEOF",
    "bash <<'EOF'\necho x > progress/parallel.json\nEOF",
    "awk '{print > \"progress/parallel.json\"}' docs/notes.md",
    "sed -n 'w progress/parallel.json' docs/notes.md",
    "awk '{print > \".git/refs/harness/parallel\"}' docs/notes.md",
    "cd progress && curl -LO https://example.com/parallel.json",
    "curl -O --output-dir progress https://example.com/parallel.json",
    "wget -P progress 'https://example.com/parallel.json'",
    "echo 'git push --mirror origin' | sh",
    "echo 'rm .git/harness-parallel-1.3' | sh",
    "python3 -c \"import os; os.chdir('progress'); open('parallel.json','w').write('{}')\"",
    "git ls-files progress/parallel.json | xargs rm -f",
    "curl -fsSLo progress/parallel.json https://example.com/data",
    "wget -qO progress/parallel.json https://example.com/data",
    "git fetch origin tag claim/ISS-9",
    'git diff --output="$(git rev-parse --show-toplevel)/progress/parallel.json"',
    'git diff --output="$D/progress/parallel.json"',
    'echo x > "$(pwd)/progress/parallel.json"',
    "git -c remote.origin.fetch=+refs/heads/main:refs/harness/parallel fetch origin",
    "python3 -c \"import subprocess; subprocess.run(['git', 'push', '--mirror', 'origin'])\"",
    "watch git push --mirror",
)


@pytest.mark.parametrize("cmd", NAMED)
@pytest.mark.parametrize("state", ["pair", "claimed"])
def test_a_command_that_names_the_records_is_refused(
    request: pytest.FixtureRequest, state: str, cmd: str
) -> None:
    """Also with a claim alone, which is in origin since the kickoff of its task."""
    project: Project = request.getfixturevalue(state)
    url = git(project.root, "remote", "get-url", "origin")
    refused(bash(project, cmd.replace("@U", url)), RECORDS)


MASSIVE = (
    "git push --all",
    "git push --all origin",
    "git push origin --al",
    "git push --branches origin",
    "git push --mirror",
    "git push --mir origin",
    "git push --m origin",
    "python3 -c \"import subprocess; subprocess.run(['git', 'push', '--all'])\"",
    "bash -c 'git push --all'",
    "git config --remove-section remote.origin",
    "git remote -v remove origin",
    "git remote add --mirror=push m /tmp/x",
    "git push --tags",
    "git push origin main --tags",
    "git push origin '+refs/*:refs/*'",
    "git push origin 'refs/tags/*'",
    "git push --prune origin 'refs/h*:refs/h*'",
    "git -c remote.origin.mirror=true push",
    "git config remote.origin.mirror true",
    "git fetch origin '+refs/*:refs/*'",
    "git for-each-ref --format='delete %(refname)' | git update-ref --stdin",
    "git for-each-ref --format='%(refname)' | xargs -n1 git update-ref -d",
    "for r in $(git for-each-ref --format='%(refname)'); do git update-ref -d $r; done",
    "git filter-branch -- --all",
    "git fast-import < dump",
    "git remote remove origin",
    "git remote set-url origin /tmp/x",
    "git remote rename origin old",
    "echo x > .git/packed-refs",
    "rm .git/packed-refs",
    "echo x >> .git/config",
)


@pytest.mark.parametrize("cmd", MASSIVE)
def test_a_command_that_reaches_the_records_among_others(pair: Project, cmd: str) -> None:
    refused(bash(pair, cmd), RECORDS)


def test_a_local_copy_of_a_claim_is_not_pushed_back(claimed: Project) -> None:
    """`git fetch --tags` brings the claims: pushing every tag would revive a released one."""
    allowed(bash(claimed, "git fetch --tags origin"))
    allowed(bash(claimed, "git push origin --tags"))
    refused(bash(claimed, "git fetch --tags origin && git push origin --tags"), RECORDS)
    git(claimed.root, "tag", "claim/ISS-9")
    refused(bash(claimed, "git push origin --tags"), RECORDS)
    refused(bash(claimed, "git push --follow-tags"), RECORDS)
    allowed(bash(claimed, "git push origin HEAD"))


def test_formatting_everything_reaches_the_ledger(pair: Project) -> None:
    every = ("progress", ".", "", "'progress/*.json'", "'**/*.json'", "docs progress/")
    every_glob = ("'**/*.{js,ts,json}'", "'progress/**/*.json'", "'{docs,progress}/*'", "'./**/*'")
    for what in (*every, *every_glob):
        allowed(bash(pair, f"npx prettier --write {what}"))
    pair.write("progress/parallel.json", "[]\n")
    for what in (*every, *every_glob):
        refused(bash(pair, f"npx prettier --write {what}"), RECORDS)
        refused(bash(pair, f"prettier -w {what}"), RECORDS)
        refused(bash(pair, f"pnpm exec prettier -w {what}"), RECORDS)


def test_a_worktree_with_a_space_in_its_path(pair: Project, tmp_path: Path) -> None:
    git(pair.root, "worktree", "add", "-q", "-b", "other", str(tmp_path / "other tree"))
    (tmp_path / "other tree/run.py").write_text("print()\n")
    for cmd in (
        'make -C "../other tree" check',
        'python3 "../other tree/run.py"',
        "make -C ../other\\ tree check",
        'git -C "../other tree" add .',
        'npm --prefix="../other tree" test',
        f'make -C "{tmp_path}/other tree" check',
        'cd "../other tree" && make check',
        'touch "../other tree/x"',
    ):
        refused(bash(pair, cmd), OTHER)
    for cmd in ('cat "../other tree/run.py"', 'git -C "../other tree" log -1', "make check"):
        allowed(bash(pair, cmd))


def test_cd_past_a_link_is_the_one_of_the_shell(pair: Project, tmp_path: Path) -> None:
    """`cd link; cd ..` goes back to where the link is, not above what it points to."""
    (tmp_path / "b/harness").symlink_to(TOOLKIT / "lib")
    for cmd in (
        "cd ../b/harness && cd .. && make check",
        "cd ../b/harness/.. && make check",
        "cd harness && cd ../../b && make check",
        "cd ../b/harness; cd ..; touch x",
    ):
        refused(bash(pair, cmd), OTHER)
    for cmd in (
        "cd harness && cd .. && make check",
        "cd harness/.. && touch docs/x",
        "cd ../b/harness && cd .. && git status",
        "cd ../b/harness && cd -P .. && ls",
    ):
        allowed(bash(pair, cmd))


def test_the_ledger_of_the_index(pair: Project) -> None:
    allowed(bash(pair, "git checkout-index --all --force"))
    pair.write("progress/parallel.json", "[]\n")
    git(pair.root, "add", "-f", "progress/parallel.json")
    (pair.root / "progress/parallel.json").unlink()
    for option in ("--all --force", "-a -f", "-fa"):
        refused(bash(pair, f"git checkout-index {option}"), RECORDS)


def test_a_parent_directory_with_a_space(pair: Project, tmp_path: Path) -> None:
    home = tmp_path / "my projects"
    home.mkdir()
    for name in ("proj", "other tree", "b"):
        branch = name.replace(" ", "-")
        git(pair.root, "worktree", "add", "-q", "-b", f"x-{branch}", str(home / name))
    (home / "proj/harness").symlink_to(TOOLKIT / "lib")
    here = Project(home / "proj")
    for cmd in (
        'make -C "../other tree" check',
        'python3 "../other tree/run.py"',
        f'make -C "{home}/other tree" check',
        f'make -C "{home}/b" check',
        "make -C ../b check",
    ):
        refused(bash(here, cmd), OTHER)
    allowed(bash(here, f'make -C "{home}/proj" check'))


def test_the_list_of_conflicts_beside_a_ledger(parked: Project) -> None:
    parked.write("progress/parallel.json", "[]\n")
    allowed(bash(parked, "git diff --name-only --diff-filter=U | xargs git checkout --theirs --"))
    refused(bash(parked, "git diff --name-only | xargs git checkout --theirs --"), RECORDS)
    conflicts = "git diff --name-only --diff-filter=U | xargs git add"
    for then in ("&& git ls-files", ";git ls-files", "\ngit ls-files"):
        refused(bash(parked, f"{conflicts} {then} | xargs sed -i s/a/b/"), RECORDS)


def test_a_list_of_files_that_holds_the_ledger(pair: Project) -> None:
    lists = (
        "git ls-files",
        "rg --files",
        "git diff --name-only main",
        "find . -type f",
        "git ls-files '*.json'",
        "ls progress/*",
        "find . -name '*.json'",
        "rg -l x -t json",
    )
    verbs = ("sed -i s/a/b/", "rm -f", "git restore --", "prettier --write", "tee")
    pair.write("progress/parallel.json", "[]\n")
    for files in lists:
        for verb in verbs:
            refused(bash(pair, f"{files} | xargs {verb}"), RECORDS)
        allowed(bash(pair, f"{files} | xargs grep x"))
    whole = "npx prettier --write --ignore-unknown"
    refused(bash(pair, f"git ls-files -z | xargs -0 {whole}"), RECORDS)
    refused(bash(pair, f"git diff --name-only main | xargs {whole}"), RECORDS)
    allowed(bash(pair, "git diff --name-only main | xargs uv run ruff format"))
    allowed(bash(pair, "git diff --name-only main -- scripts | xargs sed -i s/a/b/"))
    allowed(bash(pair, "rg --files scripts | xargs sed -i s/a/b/"))
    allowed(bash(pair, "git ls-files | grep py$ | xargs sed -i s/a/b/"))
    refused(bash(pair, f"rg --files . | xargs {whole}"), RECORDS)
    refused(bash(pair, f"git diff --name-only main -- . | xargs {whole}"), RECORDS)
    for listing in ("git ls-files '*.json'", "git ls-files", "git diff --name-only main"):
        refused(bash(pair, f"sed -i s/a/b/ $({listing})"), RECORDS)
        refused(bash(pair, f"sed -i s/a/b/ `{listing}`"), RECORDS)
        refused(bash(pair, f"npx prettier --write $({listing})"), RECORDS)
        allowed(bash(pair, f"uv run ruff format $({listing})"))
        allowed(bash(pair, f"wc -l $({listing})"))
    allowed(bash(pair, "sed -i s/a/b/ $(git ls-files '*.py')"))
    allowed(bash(pair, "sed -i s/a/b/ $(git ls-files | grep py$)"))
    for what in ("'*.json'", "'p*'", "'progress/*'"):
        refused(bash(pair, f"git restore --source=main -- {what}"), RECORDS)
        refused(bash(pair, f"git checkout main -- {what}"), RECORDS)
    allowed(bash(pair, "git restore --source=main -- '*.py'"))
    for files in ("git ls-files '*.py'", "grep -rl old scripts", "ls scripts"):
        allowed(bash(pair, f"{files} | xargs sed -i s/a/b/"))


def test_formatting_what_does_not_hold_the_ledger(pair: Project) -> None:
    pair.write("progress/parallel.json", "[]\n")
    for what in (
        "docs",
        "'src/**/*.json'",
        "'*.json'",
        "'**/*.{js,ts}'",
        "'*/*/*.json'",
        "docs/notes.md",
    ):
        allowed(bash(pair, f"prettier --write {what}"))
    allowed(bash(pair, "prettier --check ."))
    allowed(bash(pair, "uv run ruff format ."))


def test_a_python_script_run_by_its_path(pair: Project) -> None:
    code = "#!/usr/bin/env python3\nfrom pathlib import Path\n"
    pair.write("sync.py", f"{code}Path('../b/report.txt').write_text('ok')\n")
    (pair.root / "sync.py").chmod(0o755)
    for cmd in ("python3 sync.py", "./sync.py", f"{pair.root}/sync.py"):
        refused(bash(pair, cmd), OTHER)


def test_a_reset_does_not_drop_the_record_of_the_pair(pair: Project) -> None:
    root = pair.root
    allowed(bash(pair, "git reset --hard origin/main"))
    pair.write(ledger.PATH.as_posix(), ledger.render([FIRST]))
    pair.commit_all("ledger")
    for cmd in ("git reset --hard origin/main", "git reset HEAD~1", "git reset --hard HEAD~1"):
        refused(bash(pair, cmd), RECORDS)
    branch = git(root, "branch", "--show-current")
    for cmd in (
        f"git switch -C {branch} origin/main",
        f"git switch --force-create {branch} HEAD~1",
        f"git checkout -B {branch} origin/main",
        f"git branch -f {branch} origin/main",
    ):
        refused(bash(pair, cmd), RECORDS)
    for cmd in (
        "git reset",
        "git reset --hard",
        "git reset docs/notes.md",
        "git reset HEAD",
        f"git switch -C {branch}",
        "git switch -C fresh origin/main",
        "git switch --force main",
        "git checkout -B fresh origin/main",
        "git switch -c fresh origin/main",
        "git branch -f fresh origin/main",
    ):
        allowed(bash(pair, cmd))
    pair.write("docs/more.md", "x\n")
    pair.commit_all("more")
    allowed(bash(pair, "git reset --soft HEAD~1"))
    git(root, "branch", "ahead")
    pair.write(ledger.PATH.as_posix(), ledger.render([FIRST, SECOND]))
    pair.commit_all("both")
    git(root, "branch", "-f", "both")
    git(root, "reset", "-q", "--hard", "ahead")
    allowed(bash(pair, "git reset --hard both"))


def test_a_fetch_configured_over_the_records(pair: Project) -> None:
    git(pair.root, "config", "--add", "remote.origin.fetch", "+refs/*:refs/*")
    refused(bash(pair, "git fetch origin"), RECORDS)
    refused(bash(pair, "git pull"), RECORDS)


def test_a_remote_configured_as_a_mirror(pair: Project) -> None:
    git(pair.root, "config", "remote.origin.mirror", "true")
    refused(bash(pair, "git push"), RECORDS)
    git(pair.root, "config", "--unset", "remote.origin.mirror")
    git(pair.root, "config", "remote.origin.push", "+refs/*:refs/*")
    refused(bash(pair, "git push origin"), RECORDS)


@pytest.mark.parametrize(
    "cmd",
    [
        "git ls-remote origin",
        "git ls-remote origin refs/harness/parallel",
        "git fetch origin refs/harness/parallel",
        "git for-each-ref refs/harness",
        "git show refs/harness/cache/parallel",
        "git cat-file -p refs/harness/cache/parallel",
        "git rev-parse refs/harness/cache/parallel",
        "git tag -l 'claim/*'",
        "gh api repos/o/r/git/ref/harness/parallel",
        "grep -rn refs/harness docs",
        "echo refs/harness/parallel",
        "cat .git/refs/harness/cache/parallel",
        "git push origin HEAD",
        "git push -u origin feat/1.3-x",
        "git push origin HEAD:refs/heads/feat/1.3-x",
        "git push origin --delete feat/old",
        "git tag v1.0.0",
        "git config user.name x",
        "git remote -v",
        "git update-ref refs/heads/tmp HEAD",
        "python3 harness/_parallel.py check 1.3 1.5",
        "python3 harness/_parallel_publish.py drop 1.3",
    ],
)
def test_reading_the_records_and_ordinary_git_are_allowed(pair: Project, cmd: str) -> None:
    allowed(bash(pair, cmd))


def test_a_branch_whose_name_starts_with_harness(pair: Project) -> None:
    git(pair.root, "branch", "harness/tidy")
    allowed(bash(pair, "git push origin harness/tidy"))
    refused(bash(pair, "git push origin harness/other"), RECORDS)


LEDGER = "progress/parallel.json"


@pytest.mark.parametrize("path", [LEDGER, f"./{LEDGER}", "docs/../progress/parallel.json"])
def test_the_ledger_is_not_written_with_the_write_tool(pair: Project, path: str) -> None:
    refused(write(pair, path), RECORDS)
    refused(write(pair, pair.root / path), RECORDS)


@pytest.mark.parametrize(
    "cmd",
    [
        f"echo '{{}}' > {LEDGER}",
        f"rm {LEDGER}",
        f"cd progress && rm parallel.json && git add {LEDGER}",
        f"git checkout main -- {LEDGER}",
        f"git rm --cached {LEDGER}",
        f"sed -i s/1.3/1.5/ {LEDGER}",
        f"python3 -c \"open('{LEDGER}', 'w')\"",
        f"F={LEDGER}; echo x > $F",
        f"echo x > {LEDGER}.tmp",
    ],
)
def test_the_ledger_is_not_written_from_the_shell(pair: Project, cmd: str) -> None:
    pair.write(LEDGER, "{}\n")
    refused(bash(pair, cmd), RECORDS)


def test_the_ledger_through_a_symlink(pair: Project) -> None:
    (pair.root / "l.json").symlink_to(pair.root / LEDGER)
    refused(write(pair, "l.json"), RECORDS)
    refused(bash(pair, "echo x > l.json"), RECORDS)
    allowed(bash(pair, f"cat {LEDGER}"))


@pytest.mark.parametrize("name", ["harness-parallel-1.5", "harness-parallel-merge"])
def test_the_tokens_of_a_linked_worktree(linked: Project, name: str) -> None:
    """In a linked worktree they are outside the project."""
    path = git(linked.root, "rev-parse", "--path-format=absolute", "--git-path", name)
    refused(write(linked, path), RECORDS)
    refused(bash(linked, f"echo x > {path}"), RECORDS)
    refused(bash(linked, f"rm -f {path}"), RECORDS)
    common = git(linked.root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    assert bash(linked, f"rm {common}/harness-claim-task-1.5").returncode == BLOCKED


# ── without a pair, without origin ────────────────────────────────────────────


@pytest.mark.parametrize("remote", [True, False], ids=["origin", "no origin"])
def test_without_a_pair_nothing_changes(alone: Project, remote: bool) -> None:
    if not remote:
        git(alone.root, "remote", "remove", "origin")
    allowed(write(alone, "../b/docs/notes.md"))
    for cmd in (
        "echo x > ../b/docs/notes.md",
        "cd ../b && make check",
        "make -C ../b check",
        "bash ../b/run.sh",
        "git -C ../b add -A",
        "git -C ../b checkout -- docs",
        "git worktree remove ../b",
        "git push --all",
        "git push --mirror",
        "git push --tags",
        "git remote set-url origin /tmp/x",
        "git update-ref refs/harness/parallel HEAD",
        f"echo '{{}}' > {LEDGER}",
        "if true; then rm src/pkg/a.py; fi",
        "rm -rf ../$NAME",
    ):
        allowed(bash(alone, cmd))


@pytest.mark.parametrize(
    ("cmd", "code"),
    [
        ("(cd src/pkg; ls); touch new.py", BLOCKED),  # its `cd` counts for the whole line
        ("cd src/pkg; (cd /tmp; ls); touch new.py", 0),
        ("(cd /tmp && ls); touch docs/x", 0),
        ("(D=src/pkg; ls); touch $D/new.py", BLOCKED),
        ("(cd ../b && git status) && make check", 0),
        ("(rm src/pkg/a.py)", BLOCKED),
    ],
)
def test_without_a_pair_subshells_are_read_as_before(alone: Project, cmd: str, code: int) -> None:
    """The answers of the guard before it knew where a subshell ends."""
    assert bash(alone, cmd).returncode == code


def test_the_lexer_says_which_subshell_a_command_is_in() -> None:
    found = _shell.split("a; (b; (c); d) | e; (f)\ng")
    names = {c.words[0].raw: c.subshell for c in found}
    assert names["a"] == names["e"] == names["g"] == ()
    assert names["b"] == names["d"] != names["f"]
    assert names["c"][:1] == names["b"] and len(names["c"]) == 2
    assert _shell.split("x )")[0].subshell == ()


def test_without_origin_there_are_no_records(alone: Project) -> None:
    git(alone.root, "remote", "remove", "origin")
    for cmd in ("git update-ref refs/harness/parallel HEAD", "git tag claim/ISS-9"):
        allowed(bash(alone, cmd))


def test_a_mirror_push_would_delete_a_live_claim(claimed: Project) -> None:
    refused(bash(claimed, "git push --mirror"), RECORDS)
    refused(bash(claimed, "git push origin '+refs/*:refs/*'"), RECORDS)
    allowed(bash(claimed, "git push --all"))
    allowed(bash(claimed, "cd ../b && make check"))


def test_the_ledger_stays_protected_after_the_pair(alone: Project) -> None:
    """`validate` reads it for ever."""
    alone.write(LEDGER, "{}\n")
    refused(write(alone, LEDGER), RECORDS)
    refused(bash(alone, f"rm {LEDGER}"), RECORDS)
    allowed(bash(alone, "cd ../b && make check"))


def test_a_shell_that_an_earlier_call_left_there(pair: Project) -> None:
    """The hook payload says where the shell is now."""

    def there(cmd: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        return pair.run("guard_bash.sh", {**bash_payload(cmd), "cwd": str(cwd)})

    refused(there("make check", other(pair)), OTHER)
    refused(there("touch x", other(pair)), OTHER)
    refused(there("git add -A", other(pair)), OTHER)
    refused(there("touch ../../b/x", pair.root / "docs"), OTHER)
    refused(there("cd ../../b && make", pair.root / "docs"), OTHER)
    allowed(there("git status", other(pair)))
    allowed(there(f"cd {pair.root}", other(pair)))
    allowed(there("make check", pair.root / "docs"))


# ── §4.3: the conflicts of a merge of the pair ────────────────────────────────


CONFLICTS = ("docs/notes.md", "src/pkg/shared.py")


@pytest.fixture
def parked(pair: Project) -> Iterator[Project]:
    """`parallel-update` stopped with the merge half done, as step 10 leaves it."""
    root = pair.root
    pair.write("sync.sh", "echo x > docs/other.md\n")
    code = "#!/usr/bin/env python3\nfrom pathlib import Path\n"
    pair.write("sync.py", f"{code}Path('docs/other.md').write_text('x')\n")
    (root / "sync.py").chmod(0o755)
    pair.write("solve.sh", "echo x > docs/notes.md\n")
    (root / "sync.sh").chmod(0o755)
    pair.commit_all("scripts")
    git(root, "switch", "-q", "-c", "feat/1.3-a")
    for text, branch in (("ours\n", "feat/1.3-a"), ("theirs\n", "main")):
        git(root, "switch", "-q", branch)
        for rel in (*CONFLICTS, "progress/current.md"):
            pair.write(rel, text)
        pair.commit_all(branch)
    git(root, "switch", "-q", "feat/1.3-a")
    subprocess.run(["git", "merge", "--no-commit", "main"], cwd=root, capture_output=True)
    git(root, "checkout", "--ours", "progress/current.md")
    git(root, "add", "progress/current.md")
    save_state(root)
    yield pair


def save_state(root: Path, **over: object) -> None:
    paths: dict[str, dict[str, str]] = {}
    for row in git(root, "ls-files", "-u").splitlines():
        meta, path = row.split("\t")
        _, oid, stage = meta.split()
        paths.setdefault(path, {})[{"1": "base", "2": "ours", "3": "theirs"}[stage]] = oid
    state = {
        "v": 1,
        "head": git(root, "rev-parse", "HEAD"),
        "merge_head": git(root, "rev-parse", "MERGE_HEAD"),
        "paths": paths,
        **over,
    }
    saved = root / git(root, "rev-parse", "--git-path", "harness-parallel-merge")
    saved.write_text(json.dumps(state))


def test_the_files_in_conflict_can_be_written(parked: Project) -> None:
    """Even production code outside the `files:` of the subtask."""
    for rel in CONFLICTS:
        allowed(write(parked, rel))
        allowed(write(parked, parked.root / rel))
        allowed(write(parked, f"docs/../{rel}"))
    git(parked.root, "add", "-A")  # `parallel-update SHOW=1` staged them; back to step 3
    allowed(write(parked, "src/pkg/shared.py"))


@pytest.mark.parametrize("rel", [DECLARED, "src/pkg/other.py", "docs/other.md", "README.md"])
def test_nothing_else_can_be_written_meanwhile(parked: Project, rel: str) -> None:
    parked.write(rel, "x\n")
    refused(write(parked, rel), "docs/notes.md")
    for cmd in (
        "echo x > {}",
        "sort -o {} docs/notes.md",
        "ruff format {}",
        "git diff --output={}",
    ):
        assert bash(parked, cmd.format(rel)).returncode == BLOCKED, cmd


@pytest.mark.parametrize(
    "cmd",
    [
        "git reset --hard HEAD",
        "git reset",
        "git merge --abort",
        "git stash",
        "git switch main",
        "git checkout -f main",
        "git checkout main",
        "git rebase main",
        "git pull",
        "git cherry-pick main",
        'echo x > "$(pwd)/docs/other.md"',
        "echo x > $OUT",
        "git format-patch -1 HEAD",
        "curl -o docs/other.md https://example.com",
        "wget -O docs/other.md https://example.com",
        "sort docs/notes.md | uniq - docs/other.md",
        "bash sync.sh",
        "./sync.sh",
        "./sync.py",
        "python3 sync.py",
        "bash <<'EOF'\necho x > docs/other.md\nEOF",
        "wget https://example.com/data.json",
        "git diff --name-only --diff-filter=M -z | xargs -0 git restore --",
        "git ls-files docs | xargs sed -i s/a/b/",
        "ls docs/*.md | xargs -n1 ruff format",
        "find docs -name '*.md' -exec sed -i s/a/b/ {} +",
        "echo 'touch docs/other.md' | bash",
        "echo \"open('docs/other.md','w')\" | python3",
        "echo \"open('docs/other.md','w')\" | python3 -",
        "echo \"open('docs/other.md','w')\" | python3 -u",
        "sed -i.bak s/a/b/ docs/notes.md",
        "sed --in-place=.bak s/a/b/ docs/notes.md",
        "perl -pi.bak -e s/a/b/ docs/notes.md",
        "cp -b /tmp/notes.md docs/notes.md",
        "yq -i '.foo = 1' docs/config.yml",
        "yq eval --inplace '.foo = 1' docs/config.yml",
        "git restore '*.md'",
        "git checkout -f HEAD --",
        "git checkout HEAD docs/notes.md docs/other.md",
        "git checkout --theirs docs/notes.md docs/other.md",
        "git checkout-index -f docs/other.md",
        "uv --directory docs run ruff format other.py",
        "uv lock",
        "uv add requests",
        "uv remove --dev requests",
        "uv add --frozen requests",
        "uv sync --upgrade",
        "uv export --upgrade -o /tmp/requirements.txt",
        "uv pip compile requirements.in -o requirements.txt",
        "uv pip compile requirements.in --output-file=requirements.txt",
        "uv run --upgrade pytest",
        "uv run -P requests pytest",
        "git clone --filter blob:none /tmp/source docs/new",
        "uv sync",
        "git clean -fd -e docs/notes.md",
        "git clean -fd --exclude docs/notes.md",
        "git clone --depth 1 https://github.com/example/example.git .tmp/example",
        "git clone https://github.com/example/example.git",
        "uv export -o docs/requirements.txt",
        "git worktree add -b review .worktrees/review HEAD",
        "git worktree add .worktrees/review",
        "vim -es -c '%s/old/new/g' -c wq docs/other.md",
        "nvim --headless +wq docs/other.md",
        "git config -f .gitmodules submodule.foo.url /tmp/x",
        "git checkout main -- 'docs/*'",
        "curl -sO https://example.com/data.json",
        "curl --remote-name https://example.com/data.json",
        "wget -P docs https://example.com/data.json",
        "cd /tmp/nowhere-par8bd; git diff > changes.patch",
        "cd /tmp/nowhere-par8bd; git diff --output=changes.patch",
        "sed 'w docs/other.md' docs/notes.md",
        "awk '{print > \"docs/other.md\"}' docs/notes.md",
        "python3 -m json.tool feature_list.json docs/other.md",
        "cp /tmp/other.md docs/",
        "cp -r /tmp/x/. docs/",
        "rsync /tmp/notes.md docs/",
        "cp $F docs/",
        "python3 -c \"import sys; open(sys.argv[1], 'w')\" docs/other.md",
    ],
)
def test_the_stopped_merge_is_not_undone(parked: Project, cmd: str) -> None:
    refused(bash(parked, cmd), "docs/notes.md")


@pytest.mark.parametrize(
    "cmd",
    [
        "git add docs/notes.md",
        "git checkout --theirs docs/notes.md",
        "git stash list",
        "git show MERGE_HEAD:docs/notes.md > /tmp/par8bd.md",
        'echo x > "$(pwd)/docs/notes.md"',
        "cp /tmp/notes.md docs/",
        "cp /tmp/notes.md docs",
        "git restore --source HEAD -- docs/notes.md",
        "git restore -s MERGE_HEAD docs/notes.md",
        "git checkout MERGE_HEAD -- docs/notes.md",
        "git checkout MERGE_HEAD docs/notes.md",
        "uv --directory docs run ruff format notes.md",
        "uv --offline run pytest",
        "uv lock --check",
        "uv sync --frozen",
        "uv export --frozen -o /tmp/requirements.txt",
        "uv pip compile requirements.in -o /tmp/requirements.txt",
        "uv run --frozen pytest",
        "git clone --depth 1 https://github.com/example/example.git /tmp/example",
        "cd /tmp && git clone https://github.com/example/example.git",
        "git worktree add -b review ../review HEAD",
        "git worktree list",
        "vim -es -c '%s/old/new/g' -c wq docs/notes.md",
        "git config -f .gitmodules --get submodule.foo.url",
        "cd /tmp && wget https://example.com/data.json",
        "wget -P /tmp https://example.com/data.json",
        "sed -n 1,20p docs/other.md",
        "awk '{print $1}' docs/other.md",
        "awk '$1 > limit {print $0}' docs/other.md",
        "cd progress && awk '$1 > limit' current.md",
        "ls docs | sh -c 'cat'",
        "bash -n solve.sh",
        "bash --version",
        "python3 --version",
        "sed -i s/a/b/ docs/notes.md",
        "perl -pi -e s/a/b/ docs/notes.md",
        "yq -i '.foo = 1' docs/notes.md",
        "yq .foo docs/config.yml",
        "git diff --name-only | python3 -c 'import sys; print(sys.stdin.read())'",
        "git diff --name-only --diff-filter=U | xargs ruff format",
        "git diff --name-only --diff-filter=U -z | xargs -0 git add",
        "git ls-files | xargs grep -n x",
        "git ls-files | xargs sed -n 1p",
        "bash <<'EOF'\necho x > docs/notes.md\nEOF",
        "curl -s https://example.com",
        "curl -so /dev/null https://example.com",
        "wget -qO- https://example.com",
        "bash solve.sh",
        "git format-patch -1 --stdout HEAD > /tmp/par8bd.patch",
        "python3 -m json.tool feature_list.json",
        "git status && git diff --name-only --diff-filter=U",
        "make parallel-update SHOW=1",
    ],
)
def test_what_solving_it_needs(parked: Project, cmd: str) -> None:
    allowed(bash(parked, cmd))


def test_claude_does_not_commit_the_merge(parked: Project) -> None:
    """Not even when a person lets it commit: the harness checks the tree first."""
    for cmd in ("git commit --no-edit", "git commit -am x", "git -C . commit -m x"):
        res = parked.run("guard_bash.sh", bash_payload(cmd), env={"HARNESS_ALLOW_COMMIT": "1"})
        refused(res, "parallel-update")


def test_a_relative_write_is_judged_from_the_shell(pair: Project) -> None:
    payload = {**write_payload("docs/notes.md"), "cwd": str(other(pair))}
    refused(pair.run("guard_write.sh", payload), OTHER)
    allowed(pair.run("guard_write.sh", {**write_payload("docs/notes.md"), "cwd": str(pair.root)}))
    payload = {**write_payload("parallel.json"), "cwd": str(pair.root / "progress")}
    refused(pair.run("guard_write.sh", payload), RECORDS)


def test_a_lock_file_in_conflict_is_made_again(pair: Project) -> None:
    root = pair.root
    git(root, "switch", "-q", "-c", "feat/1.3-a")
    for branch in ("feat/1.3-a", "main"):
        git(root, "switch", "-q", branch)
        pair.write("uv.lock", f"{branch}\n")
        pair.commit_all(branch)
    git(root, "switch", "-q", "feat/1.3-a")
    subprocess.run(["git", "merge", "--no-commit", "main"], cwd=root, capture_output=True)
    save_state(root)
    allowed(bash(pair, "uv lock"))
    allowed(bash(pair, "uv run --upgrade pytest"))
    refused(bash(pair, "uv add requests"), "uv.lock")


def test_a_conflict_that_is_not_on_disk(parked: Project) -> None:
    (parked.root / "docs/notes.md").unlink()
    allowed(bash(parked, "git checkout --theirs docs/notes.md"))
    allowed(bash(parked, "git checkout --ours -- docs/notes.md"))
    refused(bash(parked, "git checkout --theirs docs/other.md"), "docs/notes.md")


def test_a_conflict_is_looked_for_where_the_shell_is(parked: Project) -> None:
    payload = {**bash_payload("echo x > docs/notes.md"), "cwd": str(parked.root / "src")}
    refused(parked.run("guard_bash.sh", payload), "docs/notes.md")
    payload = {**bash_payload("echo x > notes.md"), "cwd": str(parked.root / "docs")}
    allowed(parked.run("guard_bash.sh", payload))


def test_tools_that_rewrite_files_meanwhile(parked: Project) -> None:
    refused(bash(parked, "ruff format"), "docs/notes.md")
    refused(bash(parked, "uv run ruff check --fix src"), "docs/notes.md")
    allowed(bash(parked, "uv run ruff format src/pkg/shared.py"))
    allowed(bash(parked, "sort -o docs/notes.md docs/notes.md"))
    for cmd in ("ruff format --check", "ruff check src", "uv run pytest", "git diff", "make check"):
        allowed(bash(parked, cmd))


def test_the_exception_lifts_no_other_protection(parked: Project) -> None:
    paths = {
        p: {"ours": "0" * 40}
        for p in ("tests/acceptance/test_1.1.1.py", "progress/review_1.1.1.md", "harness.toml")
    }
    git(parked.root, "add", "-A")
    save_state(parked.root, paths=paths)
    refused(write(parked, "docs/other.md"), "harness.toml")  # the state is good
    for rel in (*paths, LEDGER, "../b/docs/notes.md", ".git/harness-parallel-merge"):
        assert write(parked, rel).returncode == BLOCKED, rel


def test_a_file_in_conflict_that_is_a_link(parked: Project) -> None:
    (parked.root / "src/pkg/shared.py").unlink()
    (parked.root / "src/pkg/shared.py").symlink_to(parked.root / "src/pkg/other.py")
    assert write(parked, "src/pkg/shared.py").returncode == BLOCKED


def test_a_conflict_solved_by_deleting(parked: Project) -> None:
    allowed(bash(parked, "rm src/pkg/shared.py"))
    allowed(bash(parked, "git rm src/pkg/shared.py"))
    assert bash(parked, f"rm {DECLARED}").returncode == BLOCKED
    assert bash(parked, "echo x > src/pkg/shared.py").returncode == BLOCKED  # as ever


def test_only_the_harness_finishes_that_merge(parked: Project) -> None:
    refused(bash(parked, "git merge --continue"), "make parallel-update")
    refused(bash(parked, "git -C . merge --cont"), "make parallel-update")


def test_the_exception_needs_the_merge(parked: Project) -> None:
    git(parked.root, "merge", "--abort")
    assert write(parked, "src/pkg/shared.py").returncode == BLOCKED
    allowed(write(parked, DECLARED))
    allowed(write(parked, "docs/other.md"))


@pytest.mark.parametrize(
    "over",
    [
        {"head": "0" * 40},
        {"merge_head": "0" * 40},
        {"v": 2},
        {"paths": {}},
        {"paths": {"src/pkg/shared.py": {"base": "0" * 40}}},
        {"paths": ["src/pkg/shared.py"]},
        {"more": 1},
    ],
    ids=str,
)
def test_the_exception_needs_the_saved_state(parked: Project, over: dict[str, object]) -> None:
    save_state(parked.root, **over)
    refused(write(parked, "src/pkg/shared.py"), "make parallel-update")
    allowed(write(parked, DECLARED))


@pytest.mark.parametrize("text", ["", "not json", "[]", "null"])
def test_a_broken_saved_state_opens_nothing(parked: Project, text: str) -> None:
    (parked.root / ".git/harness-parallel-merge").write_text(text)
    refused(write(parked, "src/pkg/shared.py"), "make parallel-update")


def test_a_git_that_fails_blocks(alone: Project, tmp_path: Path) -> None:
    """It does not say that there is no pair."""
    real = subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()
    for broken in ("for-each-ref", "remote"):
        pair_up(alone.root)
        fake = tmp_path / broken / "git"
        fake.parent.mkdir()
        fake.write_text(f'#!/bin/sh\n[ "$1" = {broken} ] && exit 1\nexec {real} "$@"\n')
        fake.chmod(0o755)
        path = f"{fake.parent}:/usr/local/bin:/usr/bin:/bin"
        res = alone.run("guard_bash.sh", bash_payload("touch docs/x"), env={"PATH": path})
        assert res.returncode == BLOCKED
        assert f"git {broken} failed" in res.stderr


def test_outside_a_repository_nothing_changes(tmp_path: Path) -> None:
    (tmp_path / "harness").symlink_to(TOOLKIT / "lib")
    allowed(Project(tmp_path).run("guard_bash.sh", bash_payload("touch docs/x")))


def test_a_merge_that_is_not_of_the_pair(parked: Project) -> None:
    (parked.root / ".git/harness-parallel-merge").unlink()
    refused(write(parked, "src/pkg/shared.py"), "NOT in the declared")
