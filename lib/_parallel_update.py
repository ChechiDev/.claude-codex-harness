#!/usr/bin/env python3
"""Bring origin/main into a line of the pair, and release a pair that is over (docs:
parallel design, §3 and §4).

Usage: python3 _parallel_update.py update
       python3 _parallel_update.py show
       python3 _parallel_update.py approved <print>
       python3 _parallel_update.py release [<line>]
       python3 _parallel_update.py make | make-release   (the recipes of harness.mk)
  update    merge origin/main into the branch of this worktree. What the harness derives is
            solved here: PLAN.md (the text of whoever changed it, its index made again),
            feature_list.json (made again), progress/current.md (ours), progress/history.md
            and progress/parallel.json (both). If that is all, it commits the merge and runs
            make check. A sealed file in conflict undoes the merge: its line is planned
            again. Any other conflict stops it half done, for a person to decide
            If every line is closed in origin/main it releases the pair instead
  show      stage the solved files, print the whole index against HEAD, and its print
  approved  commit exactly what has that print, if its seals, its plan and make check are
            fine. Otherwise nothing is committed and the merge stays open
  release   delete the registry of a pair that is over; <line>: give up that line
  make      the same, from the variables SHOW, APPROVED and ABANDON

The print names the tree of the index and its two parents. A stopped merge is two files of
the git dir (`_parallel_guard`): the state, with the files Claude may write meanwhile, and
the merge this program is making, with the tree it left. They are written before each step,
so running `update` again after a crash goes on from there.

Without an `origin` remote or without a pair nothing changes. Every refusal is one line:
`[FAIL] parallel: <reason> → <action>`.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, replace
from pathlib import Path, PurePosixPath

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _config
import _guard
import _issue
import _oracle
import _parallel
import _parallel_guard as parked
import _parallel_ledger as ledger
import _parallel_pair as pair
import _parallel_publish as publish
import _parallel_registry as registry
import _seal_required
import sync_plan
from _parallel import Refusal, Refused
from _parallel_guard import Left
from _parallel_registry import Line, Registry
from _status import say

UPDATE = "make parallel-update"
SHOW = f"{UPDATE} SHOW=1"
VARIABLES = ("SHOW", "APPROVED", "ABANDON")
RUN_CHECK = Path(__file__).parent / "run_check.sh"
CURRENT = "progress/current.md"
HISTORY = "progress/history.md"
LEDGER = ledger.PATH.as_posix()
PLAN_MD = sync_plan.PLAN_MD.as_posix()
FEATURES = sync_plan.OUT_FILE.as_posix()
DERIVED = (PLAN_MD, FEATURES, CURRENT, HISTORY, LEDGER)
SEALED_DOCS = ("docs/stack.md", "docs/releases.md")
Conflicts = dict[str, dict[str, str]]
RE_ENTRY = re.compile(r"^(?=## )", re.MULTILINE)
RE_PRINT = re.compile(r"[0-9a-f]{40}")


def _refuse(reason: str, action: str) -> Refused:
    return Refused(Refusal(reason, action))


# ── git ──────────────────────────────────────────────────────────────────────

_git = publish._git


def _oid(name: str) -> str:
    """The commit <name> is, "" when there is none (rc 1). A git that fails is not that."""
    res = registry._git("rev-parse", "-q", "--verify", f"{name}^{{commit}}")
    if res.returncode not in (0, 1):
        said = _issue._one_line(res.stderr) or f"rc {res.returncode}"
        raise _refuse(f"git cannot say what {name} is: {said}", "fix it and run it again")
    return res.stdout.strip()


def _has(commit: str, other: str) -> bool:
    return registry._git("merge-base", "--is-ancestor", other, commit).returncode == 0


def _git_file(name: str) -> Path:
    return Path(_git("rev-parse", "--git-path", name).rstrip("\n"))


def _prefix() -> str:
    return _git("rev-parse", "--show-prefix").rstrip("\n")


def _unmerged() -> Conflicts:
    try:
        return parked.unmerged(Path(_git("rev-parse", "--show-toplevel").rstrip("\n")))
    except RuntimeError as exc:
        raise _refuse(str(exc), "fix it and run it again") from exc


def _from_top(paths: Iterable[str]) -> list[str]:
    return [f":(top,literal){path}" for path in paths]


def _status() -> dict[str, str]:
    """path from the top -> its two letters in git status."""
    out = _git("status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all")
    return {row[3:]: row[:2] for row in out.split("\0") if row}


@contextlib.contextmanager
def _only_one() -> Iterator[None]:
    with _git_file(f"{parked.MERGE_LEFT}.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise _refuse("another parallel-update is running here", "wait for it") from exc
        yield


# ── the merge that is being made ─────────────────────────────────────────────


def _put(name: str, data: dict[str, object]) -> None:
    path = _git_file(name)
    tmp = path.with_name(f"{path.name}.tmp")
    tmp.write_text(json.dumps({"v": parked.MERGE_VERSION, **data}), "utf-8")
    os.replace(tmp, path)


def _save_left(left: Left) -> None:
    _put(parked.MERGE_LEFT, asdict(left))


def _save_state(left: Left, paths: Conflicts) -> None:
    _put(parked.MERGE_STATE, {"head": left.head, "merge_head": left.merge_head, "paths": paths})


def _read(name: str) -> str:
    path = _git_file(name)
    return path.read_text("utf-8") if path.exists() else ""


def _saved_left() -> Left | None:
    text = _read(parked.MERGE_LEFT)
    return parked.parse_left(text) if text else None


def _saved_paths(left: Left) -> Conflicts:
    """The files in conflict of <left>; nothing when it had none, or not yet said so."""
    text = _read(parked.MERGE_STATE)
    if not text:
        return {}
    head, merge_head, paths = parked._parse_state(text)
    return paths if (head, merge_head) == (left.head, left.merge_head) else {}


def _in_progress() -> Left | None:
    """The merge of this program that is half done here. One whose commit was already made
    only has its files left: they go."""
    left, now = _saved_left(), _oid("MERGE_HEAD")
    if left is None or left.merge_head != now:
        return None
    if _oid("HEAD") == left.head:
        return left
    if _git("log", "-1", "--format=%P").split() == [left.head, now]:
        _forget_merge()
    return None


def _require_no_merge() -> None:
    if _oid("MERGE_HEAD"):
        raise _refuse(
            "a merge that parallel-update did not start, or whose HEAD moved, is half done here",
            f"the human ends it or undoes it (git merge --abort), then {UPDATE}",
        )


def _forget_merge() -> None:
    """The files stay as they are: only the merge in progress is over."""
    if _oid("MERGE_HEAD"):
        _git("merge", "--quit")
    _git_file(parked.MERGE_STATE).unlink(missing_ok=True)


def _forget_all() -> None:
    _forget_merge()
    _git_file(parked.MERGE_LEFT).unlink(missing_ok=True)


def _undo() -> None:
    _git("merge", "--abort")
    _forget_all()


def _merge(main: str) -> None:
    """Whatever the settings of the person are: no commit, no fast forward, and no older
    resolution taken without asking."""
    options = f"branch.{_git('branch', '--show-current').strip()}.mergeOptions="
    settings = ("rerere.enabled=false", "merge.autoStash=false", options)
    given = [word for setting in settings for word in ("-c", setting)]
    res = registry._git(*given, "merge", "--quiet", "--no-commit", "--no-ff", main)
    if _oid("MERGE_HEAD") != main:
        if not _git_file("MERGE_HEAD").exists():
            _git_file(parked.MERGE_LEFT).unlink(missing_ok=True)
        said = _issue._one_line(res.stderr or res.stdout)
        raise _refuse(f"git merge did not start: {said}", f"fix it, then {UPDATE}")


# ── what is derived ──────────────────────────────────────────────────────────


def _text_in(commit: str, rel: str) -> str | None:
    data = publish._in_tree(commit, rel)
    return None if data is None else data.decode("utf-8")


def _sides(left: Left, rel: str) -> tuple[str | None, str | None]:
    return _text_in(left.head, rel), _text_in(left.merge_head, rel)


def _body(text: str | None) -> str | None:
    """PLAN.md without its generated index."""
    return None if text is None else sync_plan.with_index(text, "")


def _plan_text(left: Left) -> tuple[str | None, bool]:
    """(PLAN.md with the text of the side that changed it, whether both did)."""
    ours, theirs = _sides(left, PLAN_MD)
    bases = _git("merge-base", left.head, left.merge_head).split()
    base = _body(_text_in(bases[0], PLAN_MD)) if bases else None
    if _body(ours) in (base, _body(theirs)):
        return theirs, False
    return ours, _body(theirs) != base


def _history(ours: str, theirs: str) -> str:
    """The log of main, and after it the entries that only this branch has."""
    known = {entry.strip() for entry in RE_ENTRY.split(theirs)}
    new = [entry for entry in RE_ENTRY.split(ours)[1:] if entry.strip() not in known]
    if not new:
        return theirs
    return "\n\n".join([theirs.rstrip("\n"), "".join(new).rstrip("\n")]) + "\n"


def _put_file(rel: str, text: str | None) -> None:
    if text is not None:
        Path(rel).parent.mkdir(parents=True, exist_ok=True)
        Path(rel).write_bytes(text.encode())


def _parsed_plan() -> sync_plan.PlanParser:
    parser = sync_plan.PlanParser(sync_plan.PLAN_DIR)
    parser.parse()
    return parser


def _solve_derived(left: Left, unmerged: Conflicts) -> None:
    """Computed from the two commits, so that it can be done again."""
    current, _ = _sides(left, CURRENT)
    _put_file(CURRENT, current)
    if current is None:  # this branch has none, so neither has the merge
        _git("rm", "--quiet", "--force", "--ignore-unmatch", "--", CURRENT)
    ours, theirs = _sides(left, LEDGER)
    both = ours is not None and theirs is not None
    _put_file(LEDGER, ledger.union(ours or "", theirs or "") if both else ours or theirs)
    if f"{_prefix()}{HISTORY}" in unmerged:
        ours, theirs = _sides(left, HISTORY)
        _put_file(HISTORY, ours if theirs is None else _history(ours or "", theirs))
    _put_file(PLAN_MD, _plan_text(left)[0])
    ours, theirs = _sides(left, FEATURES)
    _put_file(FEATURES, ours if theirs is None else theirs)  # it has the name of the project
    for path, text in sync_plan._outputs(sync_plan.build(_parsed_plan())).items():
        _put_file(path.as_posix(), text)
    _git("add", "--", *(rel for rel in DERIVED if Path(rel).exists()))


def _tree_without(paths: Iterable[str]) -> str:
    """The tree of the index without <paths> (from the top)."""
    with tempfile.TemporaryDirectory() as folder:
        index = f"{folder}/index"
        shutil.copyfile(_git_file("index"), index)
        if gone := _from_top(paths):
            options = ("--cached", "--quiet", "--force", "--ignore-unmatch")
            _git("rm", *options, "--", *gone, index=index)
        return _git("write-tree", index=index).strip()


# ── what nobody may solve by hand ────────────────────────────────────────────


def _sealed(paths: Iterable[str]) -> list[str]:
    """Those that only a gate changes: the plan, the oracles, what Codex or the human own,
    and the inputs of the I4 and I5 contracts."""
    prefix = _prefix()
    here = {path: posixpath.relpath(path, prefix or ".") for path in paths}
    if config := [path for path, rel in here.items() if rel == _config.CONFIG_FILE]:
        return config  # with it in conflict no other path can be classified
    by_name = [
        path
        for path, rel in here.items()
        if rel.startswith("docs/plan/")
        or rel in SEALED_DOCS
        or _guard.classify(rel) not in (None, "src")
    ]
    if by_name or not here:
        return by_name  # its files in conflict would not let the contracts be read
    inputs = _parallel.sealed_among(frozenset(here.values()))
    return [path for path, rel in here.items() if rel in inputs]


def _require_solvable(left: Left, conflicts: Conflicts) -> None:
    """Before anything is written: otherwise the merge is undone, and nothing of it stays."""
    try:
        sealed = _sealed(conflicts)
        if not sealed:
            _config.load(Path.cwd())  # git may join two right ones into a wrong one
    except _config.ConfigError as exc:
        _undo()
        raise _refuse(
            f"the merged {_config.CONFIG_FILE} is not valid ({exc}): the merge is undone",
            f"the human makes both versions agree in this branch, then {UPDATE}",
        ) from exc
    if _plan_text(left)[1]:
        sealed.append(f"{_prefix()}{PLAN_MD}")
    errors = [] if sealed else _parsed_plan().errors
    if not sealed and not errors:
        return
    _undo()
    again = (
        "the leader explains it and guides, one question at a time, the re-plan of this line "
        f"by its gate, which seals it again ({publish.GATES} task|issue|plan <id>); then {UPDATE}"
    )
    if sealed:
        names = ", ".join(sorted(sealed))
        raise _refuse(f"both sides changed what is sealed ({names}): the merge is undone", again)
    raise _refuse(f"the merged docs/plan is not valid ({errors[0]}): the merge is undone", again)


# ── update ───────────────────────────────────────────────────────────────────


def _stop(paths: Iterable[str]) -> Refused:
    return _refuse(
        f"the merge of origin/main is half done, in conflict in {', '.join(sorted(paths))}",
        "the leader explains both versions of each one, asks the human one at a time and "
        f"writes what they choose (only those files), then {SHOW}",
    )


def _changed_outside(left: Left, paths: Iterable[str]) -> list[str]:
    """What is not as the merge left it, in the index or in the files, but for <paths>."""
    ours = set(paths)
    loose = {path for path, state in _status().items() if state[1] != " "} - ours
    if left.tree and not {p for p, state in _status().items() if "U" in state} - ours:
        now = _tree_without(ours)
        diff = _git("diff-tree", "-r", "-z", "--name-only", "--no-renames", left.tree, now)
        loose |= set(filter(None, diff.split("\0")))
    return sorted(loose)


def _require_as_left(left: Left, paths: Iterable[str]) -> None:
    if changed := _changed_outside(left, paths):
        raise _refuse(
            f"{', '.join(changed)} changed after the merge, and is not in conflict",
            f"the human puts it back (git restore --source={left.tree} --staged --worktree "
            f"-- <file>; a new file: delete it), then {UPDATE}",
        )


def _point(branch: str, commit: str, head: str) -> None:
    """The branch moves in one step, if it is still where the merge started."""
    message = f"merge {_issue.BASE}: made by parallel-update"
    _git("update-ref", "-m", message, f"refs/heads/{branch}", commit, head)


def _commit(left: Left, tree: str) -> None:
    branch = _git("branch", "--show-current").strip()
    if not branch:
        raise _refuse("HEAD is on no branch", "switch to the branch of the line")
    signed = registry._git("config", "--type=bool", "commit.gpgsign").stdout.strip() == "true"
    parents = ("-p", left.head, "-p", left.merge_head)
    message = f"Merge {_issue.BASE} into {branch}"
    sign = ("-S",) if signed else ()
    made = _git("commit-tree", *sign, *parents, "-m", message, tree).strip()
    _point(branch, made, left.head)
    _forget_merge()


def _check() -> bool:
    """make check by its trusted launcher. Of a red one, the end of its log."""
    fd, log = tempfile.mkstemp(prefix="harness-check-update.")
    os.close(fd)
    # Of the make that called this, or what would make the check another one.
    ours = ("MAKE", "MFLAGS", "HARNESS_CHECK_CMD", "HARNESS_ASSUME_APPROVED", *VARIABLES)
    env = {name: value for name, value in os.environ.items() if not name.startswith(ours)}
    env["CLAUDE_PROJECT_DIR"] = str(Path.cwd())
    command = ["bash", str(RUN_CHECK), "--decision", "--record", "--log", log]
    if subprocess.run(command, env=env, check=False).returncode == 0:
        return True
    print("\n".join(Path(log).read_text("utf-8", "replace").splitlines()[-30:]))
    print(f"(log: {log})")
    return False


def _checked() -> int:
    """After the commit. The merge is remembered until its check is green."""
    if not _check():
        raise _refuse(
            "the merge of origin/main is committed, but make check is red",
            f"fix it in this line, then {UPDATE} (it runs the check again)",
        )
    _forget_all()
    say("OK", f"parallel: {_issue.BASE} is in this branch, and make check is green")
    return 0


def _go_on(left: Left) -> int:
    """From the merge half done to its commit, or to where a person decides."""
    paths = _saved_paths(left)
    if not left.tree:
        unmerged = _unmerged()
        if not paths:
            derived = {f"{_prefix()}{rel}" for rel in DERIVED}
            paths = {path: oids for path, oids in unmerged.items() if path not in derived}
            _require_solvable(left, paths)
            if paths:
                _save_state(left, paths)
        _solve_derived(left, unmerged)
        left = replace(left, tree=_tree_without(paths))
        _save_left(left)
    if paths:
        raise _stop(paths)
    _require_as_left(left, ())
    _commit(left, left.tree)
    return _checked()


def _folders(path: str) -> set[str]:
    return {folder.as_posix() for folder in PurePosixPath(path).parents}


def _require_nothing_overwritten(main: str) -> None:
    """git merge replaces an ignored file with the one main brings, and does not ask."""
    head = _oid("HEAD")
    base = _git("merge-base", head, main).split()[0]
    brought = ("diff", "--name-only", "-z", "--no-renames", "--no-ext-diff", "--diff-filter=d")
    ignored = ("ls-files", "-z", "-o", "-i", "--exclude-standard", "--full-name", "--", ":/")
    new = set(filter(None, _git(*brought, base, main).split("\0")))
    folders = {folder for path in new for folder in _folders(path)}
    here = filter(None, _git(*ignored).split("\0"))
    if lost := [p for p in here if p in new or p in folders or new & _folders(p)]:
        raise _refuse(
            f"{', '.join(lost[:5])} is ignored here, and {_issue.BASE} brings a file there",
            f"the human moves it away, then {UPDATE}",
        )


def _start(main: str) -> int:
    if dirty := sorted(_status()):
        raise _refuse(
            f"the tree has uncommitted changes ({', '.join(dirty[:5])})",
            f"the human commits or removes them, then {UPDATE}",
        )
    _parallel._require_nothing_hidden()
    _require_nothing_overwritten(main)
    left = Left(_oid("HEAD"), main)
    if not left.head:
        raise _refuse("git does not say which commit HEAD is", f"check it, then {UPDATE}")
    _save_left(left)
    _merge(main)
    return _go_on(left)


def _up_to_date(main: str) -> int:
    left = _saved_left()
    if left and _has("HEAD", left.merge_head):
        return _checked()  # it was red, or it never ran
    _forget_all()
    say("OK", f"parallel: this branch already has {_issue.BASE} ({main[:10]})")
    return 0


def _mine(found: Registry) -> Line:
    """What this worktree works on: its line, or the issue that pauses it once its branch
    is the one that is here."""
    mine = next((line for line in found.lines if registry.is_mine(line)), None)
    if mine and mine.interrupt and _git("branch", "--show-current").strip() != mine.branch:
        return pair._member(found, mine.interrupt.id)
    if mine is None:
        raise _refuse(
            f"this worktree has no line of the pair ({found})", "run it in the worktree of one"
        )
    return mine


def _require_root() -> None:
    pair._require_project()
    if Path.cwd().resolve() != _oracle.ROOT:
        raise _refuse(f"this is not the project root ({_oracle.ROOT})", "run it there")


def _update() -> int:
    left = _in_progress()
    if left:
        return _go_on(left)
    snapshot = registry.read()
    if snapshot is None:
        say("SKIP", f"parallel: {pair.NO_PAIR}, so there is nothing to update")
        return 0
    found = snapshot.registry
    main = pair._refresh_main().refs[registry.MAIN]
    if not pair._open_lines(found):
        return pair.release()
    mine = _mine(found)
    waits = found.paused_by(mine.id)
    if waits and _parallel.closed_in_main(mine.id):
        raise _refuse(
            f"{mine.id} is closed in {_issue.BASE}, and {waits.id} still waits for it",
            f"./harness/issue.sh resume, and then {UPDATE}",
        )
    if _parallel.closed_in_main(mine.id):
        other = pair._other(found, mine.id)
        say(
            "OK",
            f"parallel: {mine.id} is closed in {_issue.BASE}: nothing to update. The pair "
            f"stays until {other.id} ({other.owner}) is too",
        )
        return 0
    publish._require_mine(found, mine.id)
    _require_no_merge()
    return _up_to_date(main) if _has("HEAD", main) else _start(main)


def release() -> int:
    if not _parallel._has_origin():
        say("SKIP", "parallel: no origin remote, so there is no pair to release")
        return 0
    return pair.release()


def update() -> int:
    if not _parallel._has_origin():
        say("SKIP", "parallel: no origin remote, so there is no pair to update")
        return 0
    _require_root()
    with _only_one():
        return _update()


# ── show and approved ────────────────────────────────────────────────────────


def _stopped() -> tuple[Left, list[str]]:
    """The merge that waits for a person, and its files in conflict."""
    left = _in_progress()
    paths = sorted(_saved_paths(left)) if left else []
    if left and left.tree and paths:
        return left, paths
    if left is None:
        _require_no_merge()
    raise _refuse("no merge waits for a resolution here", UPDATE)


def _marks(data: bytes, width: int) -> Counter[bytes]:
    """The lines of <data> that may be conflict markers of that width."""
    size = b"%d" % width
    line = rb"^(?:[<|>]{%b}(?: .*)?|={%b})\r?$" % (size, size)
    return Counter(re.findall(line, data, re.MULTILINE))


def _marked(left: Left, path: str) -> bool:
    """It has more markers than the two sides explain: a title underlined with `=======`
    is no marker."""
    file = Path(_git("rev-parse", "--show-toplevel").rstrip("\n")) / path
    if file.is_symlink() or not file.is_file():
        return False
    here = posixpath.relpath(path, _prefix() or ".")
    attr = _git("check-attr", "-z", "conflict-marker-size", "--", here).split("\0")[2]
    width = int(attr) if attr.isdecimal() and int(attr) else 7
    base, ours, theirs = (
        _marks(publish._git_bytes("cat-file", "-p", oid) if oid else b"", width)
        for oid in (_saved_paths(left)[path].get(side) for side in ("base", "ours", "theirs"))
    )
    known = ours | theirs | (ours + theirs - base)
    return bool(_marks(file.read_bytes(), width) - known)


def _require_solved(left: Left, paths: Iterable[str]) -> None:
    if marked := [path for path in paths if _marked(left, path)]:
        raise _refuse(f"{', '.join(marked)} still has conflict markers", f"solve it, then {SHOW}")


def _print_of(left: Left, tree: str) -> str:
    text = f"tree {tree}\nparent {left.head}\nparent {left.merge_head}\n"
    return hashlib.sha256(text.encode()).hexdigest()[:40]


def _diff(*args: str) -> str:
    return _git("diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-color", *args)


def _show() -> int:
    left, paths = _stopped()
    _require_solved(left, paths)
    known = _status()  # a file that was deleted and staged is no longer anywhere
    top = Path(_git("rev-parse", "--show-toplevel").rstrip("\n"))
    there = [p for p in paths if os.path.lexists(top / p) or known.get(p, "D ") != "D "]
    if there:
        _git("add", "--all", "--force", "--", *_from_top(there))
    _require_as_left(left, paths)
    tree = _git("write-tree").strip()
    rest = [f":(top,exclude,literal){path}" for path in paths]
    print(f"── The files that were in conflict: {', '.join(paths)}\n")
    print(_diff(left.head, "--", *_from_top(paths)))
    print("── Everything else the merge brings\n")
    print(_diff("--stat", left.head, "--", ":(top)", *rest))
    print(_diff(left.head, "--", ":(top)", *rest))
    print(f"tree   {tree}\nparent {left.head} (this branch)\nparent {left.merge_head} (main)\n")
    say("OK", f"parallel: if the human approves it: {UPDATE} APPROVED={_print_of(left, tree)}")
    return 0


def _require_print(left: Left, paths: list[str], approved: str) -> str:
    """The index and the files are exactly what was approved. Returns the tree."""
    _require_solved(left, paths)
    state = _status()
    if any(state.get(path, "  ")[1] != " " or "U" in state.get(path, "") for path in paths):
        raise _refuse("the files in conflict are not as they were shown", SHOW)
    top = Path(_git("rev-parse", "--show-toplevel").rstrip("\n"))
    gone = _diff("--name-only", "-z", "--no-renames", "--diff-filter=D", left.head).split("\0")
    kept = set(_git("ls-files", "-z", "--full-name", "--", ":/").split("\0"))
    out = {*gone, *paths} - kept - {""}
    back = [path for path in out if (top / path).is_symlink() or (top / path).is_file()]
    if back:
        raise _refuse(
            f"{', '.join(sorted(back))} is not in what was shown, and it is back here (ignored)",
            f"the human moves it away, then {SHOW}",
        )
    _require_as_left(left, paths)
    tree = _git("write-tree").strip()
    if _print_of(left, tree) != approved:
        raise _refuse(
            f"{approved} is not the print of what is here now", f"{SHOW}, and ask the human again"
        )
    return tree


def _require_seals() -> None:
    exempt = _seal_required.Exemptions(_guard.ROOT)
    if _guard.check_seals() | _guard.check_plan_seals(exempt):
        raise _refuse("a seal does not match the merged tree (above)", f"put it back, then {SHOW}")
    if sync_plan.main(["--check"]) != 0:
        raise _refuse("the plan is not in sync with docs/plan (above)", f"fix it, then {SHOW}")


def _approved(approved: str) -> int:
    left, paths = _stopped()
    _require_print(left, paths, approved)
    _require_seals()
    if not _check():
        raise _refuse(
            "make check is red, so the merge is not committed",
            f"solve the files in conflict again ({', '.join(paths)}), then {SHOW}",
        )
    if _stopped() != (left, paths):  # the check takes long
        raise _refuse("another merge is stopped here now", SHOW)
    _commit(left, _require_print(left, paths, approved))
    _forget_all()
    say("OK", f"parallel: {_issue.BASE} is in this branch, as approved, and make check is green")
    return 0


def _locally(command: Callable[[], int]) -> int:
    _require_root()
    with _only_one():
        return command()


# ── command line ─────────────────────────────────────────────────────────────


def _from_make(argv: list[str]) -> list[str]:
    """The variables of the recipes, which never go through a shell."""
    show, approved, given_up = (os.environ.get(n, "") for n in VARIABLES)
    if argv == ["make-release"]:
        return ["release", *([given_up] if given_up else [])]
    if argv != ["make"]:
        return argv
    if show and (approved or show != "1"):
        return []
    return ["approved", approved] if approved else ["show" if show else "update"]


def _command(argv: list[str]) -> Callable[[], int] | None:
    match argv:
        case ["update"]:
            return update
        case ["show"]:
            return lambda: _locally(_show)
        case ["approved", text] if RE_PRINT.fullmatch(text):
            return lambda: _locally(lambda: _approved(text))
        case ["release"]:
            return release
        case ["release", line] if registry.RE_LINE.fullmatch(line):
            return lambda: pair.abandon(line)
    return None


def main(argv: list[str]) -> int:
    command = _command(_from_make(argv))
    if command is None:
        print(
            "usage: make parallel-update [SHOW=1 | APPROVED=<print of SHOW=1>]\n"
            "       make parallel-release [ABANDON=<N.M|ISS-n>]",
            file=sys.stderr,
        )
        return 2
    return _parallel.refusing(command)


if __name__ == "__main__":
    # Every git below, also those of the other modules: the history that other clones see.
    os.environ.update(GIT_NO_REPLACE_OBJECTS="1", GIT_GRAFT_FILE=os.devnull)
    raise SystemExit(main(sys.argv[1:]))
