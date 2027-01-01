#!/usr/bin/env python3
"""Publish a line of the pair: the commit of its close and the only PR of the pair (docs:
parallel design, §3).

Usage: python3 _parallel_publish.py publish <N.M>
       python3 _parallel_publish.py ready <N.M|ISS-n> [<branch>]
       python3 _parallel_publish.py creating|opened <N.M|ISS-n>
       python3 _parallel_publish.py seen <N.M|ISS-n> <number>
       python3 _parallel_publish.py drop <N.M|ISS-n> [none]
  publish  after its task-close gate: commit exactly the verdict, its receipt and its review
           history, and give back the claim of the task if the gate could not. Prints the
           id when its PR is due now (harness.toml auto_pr)
  ready    before the push: every rule of the pair, and reserve its only PR in origin, for
           HEAD, which must be on <branch>. Prints that commit, the one to push, and
           `pending` or `open` (it exists: no other may be created)
  creating right before gh is asked to create the PR: from here on it may exist, whatever
           gh answers and GitHub shows
  seen     gh has just said that the PR is number <number>: record it
  opened   the PR of that reservation is open, the one GitHub lists
  drop     the attempt of this line ended without a PR: free the reservation. After
           `creating` only a person can tell: `none` says that GitHub has no such PR

review_with_codex.sh calls them. In a pair the PR of a task waits for its close, and there
is one open PR at a time. `pr` in the registry says whose: `pending` from before the push
until GitHub shows the PR, then `open`, with its number. The other line takes it only when
GitHub says that this very PR is merged or closed, or when origin/main has that line
closed: an answer that shows nothing frees nothing. Only its owner says that it is open,
or drops a reservation that made no PR.

Without an `origin` remote, without a pair or for a line outside it, they print nothing and
exit 0. Only the answer goes to stdout. Every refusal is one line on stderr:
`[FAIL] parallel: <reason> → <action>`. Each command can be run again after a crash.

One attempt of a line at a time: a lock file next to its token, held during each command.
review_with_codex.sh opens that file on descriptor ATTEMPT_FD before `ready`, so its lock
lasts until the PR step ends: nobody drops the reservation while gh is creating the PR.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _config
import _harness
import _issue
import _parallel
import _parallel_pair as pair
import _parallel_registry as registry
import _parallel_task
import _pr
import _verdict
from _parallel import Refusal, Refused
from _parallel_lock import close_lock_problems, leaving_problems, paused_problems
from _parallel_registry import Line, PullRequest, Registry, RegistryError
from _status import say
from _verdict_read import read_regular

GATE = "task-close"
APPROVED = _verdict.GATE_TOKENS[GATE]
GATES = "./harness/review_with_codex.sh"
ATTEMPT_FD = 9
RE_LAST_CLOSE = re.compile(rf"^## Round \d+: {GATE} gate, (\S+)", re.MULTILINE)
RE_APPROVED_ROUND = re.compile(rf"^## Round \d+: {GATE} gate, {APPROVED} .*\n", re.MULTILINE)


# ── the line of this worktree ────────────────────────────────────────────────


def _is_file(fd: int, other: int) -> bool:
    try:
        return os.path.samestat(os.fstat(fd), os.fstat(other))
    except OSError:  # the caller opened nothing there
        return False


@contextlib.contextmanager
def _attempt(line: str) -> Iterator[None]:
    """The only attempt of <line>. On the descriptor of the caller the lock outlives us."""
    path = registry._intent_path(line)
    with path.with_name(f"{path.name}.pr").open("a") as own:
        fd = ATTEMPT_FD if _is_file(ATTEMPT_FD, own.fileno()) else own.fileno()
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Refused(
                Refusal(f"another attempt to publish {line} is running", "wait for it and retry")
            ) from exc
        yield


def _registry_now() -> Registry | None:
    if not _parallel._has_origin():
        return None
    found = registry.read()
    return found.registry if found else None


def _require_mine(found: Registry, line: str) -> Line:
    entry = pair._member(found, line)
    if registry.is_mine(entry) and entry.interrupt:
        raise Refused(*paused_problems(entry))
    leaving = leaving_problems(found, line)
    if leaving:
        raise Refused(*leaving)
    if not registry.is_mine(entry) or entry.state != "active":
        raise Refused(
            Refusal(
                f"{line} is {entry.state} for {entry.owner}, not active in this worktree",
                f"run it in the worktree that has {line}, or join it",
            )
        )
    branch = _git("branch", "--show-current").strip()
    if branch != entry.branch:
        raise Refused(
            Refusal(f"{line} is registered on branch {entry.branch}, not {branch}", "switch to it")
        )
    return entry


def _require_on(branch: str) -> None:
    now = _git("branch", "--show-current").strip()
    if branch and now != branch:
        raise Refused(
            Refusal(f"HEAD is on {now or 'no branch'}, not {branch}", f"switch to {branch}")
        )


def _git_bytes(*args: str, index: str = "") -> bytes:
    """<index> is an index file to use in place of the one of the worktree. The history is
    the one that other clones see: no local replacement nor graft."""
    real = {"LC_ALL": "C", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": os.devnull}
    env = {**os.environ, **real, **({"GIT_INDEX_FILE": index} if index else {})}
    res = subprocess.run(["git", *args], capture_output=True, check=False, env=env)
    if res.returncode != 0:
        said = (res.stderr or res.stdout).decode("utf-8", "replace")
        raise Refused(
            Refusal(f"git {args[0]} failed: {_issue._one_line(said)}", "fix it and run it again")
        )
    return res.stdout


def _git(*args: str, index: str = "") -> str:
    return _git_bytes(*args, index=index).decode("utf-8", "surrogateescape")


# ── the close of a task: verdict, receipt and history ────────────────────────


def close_files(tid: str) -> tuple[str, str, str]:
    verdict = _verdict.verdict_path(GATE, tid)
    return verdict, _verdict.receipt_rel(verdict), _pr.history_file(GATE, tid).as_posix()


def _close_problems(tid: str, read: Callable[[str], bytes | None]) -> list[Refusal]:
    """What the close of <tid> lacks where <read> looks: the tree or a commit."""
    verdict, receipt, history = close_files(tid)
    data, seal, rounds = read(verdict), read(receipt), read(history)
    again = f"run {GATES} {GATE} {tid}"
    found = _harness.RE_VERDICT.search((data or b"").decode("utf-8", "replace"))
    if data is None or found is None or found.group(1) != APPROVED:
        return [Refusal(f"task {tid} is not {APPROVED} ({verdict})", again)]
    if set(_verdict.matrix_statuses(data.decode("utf-8", "replace"))) != {"met"}:
        return [Refusal(f"{verdict} approves without a traceability matrix all `met`", again)]
    if seal != _verdict.receipt_line(hashlib.sha256(data).hexdigest(), verdict, GATE):
        return [Refusal(f"{verdict} does not match its receipt ({receipt})", again)]
    kept, text = (
        side.decode("utf-8", "replace").replace("\r\n", "\n") for side in (rounds or b"", data)
    )
    # The whole verdict, as _pr.record writes it: a crash may have cut its round.
    whole = re.sub(r"^#", "###", text.strip(), flags=re.MULTILINE)
    last = RE_APPROVED_ROUND.split(kept)[-1].lstrip()
    if RE_LAST_CLOSE.findall(kept)[-1:] != [APPROVED] or not last.startswith(whole):
        return [Refusal(f"the approval is not whole in its review history ({history})", again)]
    return []


def _in_tree(tree: str, rel: str) -> bytes | None:
    if not _git("ls-tree", "--name-only", tree, "--", rel).strip():
        return None
    return _git_bytes("show", f"{tree}:./{rel}")


def _in_head(rel: str) -> bytes | None:
    return _in_tree("HEAD", rel)


def _require_committed(tid: str) -> None:
    problems = _close_problems(tid, _in_head)
    if problems and not _close_problems(tid, _verdict_file):
        problems = [Refusal(f"the close of {tid} is not committed", f"run {GATES} pr {tid}")]
    if problems:
        raise Refused(*problems)


def _verdict_file(rel: str) -> bytes | None:
    return read_regular(Path(rel))


def _repeats(committed: bytes, now: bytes) -> bool:
    """<now> only adds to the <committed> history the same approval again."""
    old = committed.rstrip(b"\n")
    if not now.startswith(old):
        return False
    last = RE_APPROVED_ROUND.split(old.decode("utf-8", "replace"))[-1].strip()
    start, *rounds = RE_APPROVED_ROUND.split(now[len(old) :].decode("utf-8", "replace"))
    return not start.strip() and all(text.strip() == last for text in rounds)


def _nothing_new(tid: str) -> bool:
    """HEAD already has this very close. Approved again with the same bytes, only the
    history has changed: the repeated rounds go, because half a close is never committed."""
    history = close_files(tid)[2]
    changed = [rel for rel in close_files(tid) if _in_head(rel) != _verdict_file(rel)]
    if not changed:
        return True
    if len(changed) == len(close_files(tid)):
        return False
    committed, now = _in_head(history), _verdict_file(history)
    if changed == [history] and committed and now and _repeats(committed, now):
        # Always the same temporary name: a retry takes over the one a crash left.
        _verdict.put_atomic(_verdict.OsFileSystem(), Path(history), committed, 0)
        return True
    raise Refused(
        Refusal(
            f"HEAD already has the close of {tid}, but not {', '.join(changed)} as it is here",
            f"a person commits or restores it, then {GATES} pr {tid}",
        )
    )


def _require_exact(tid: str, head: str, tree: str) -> None:
    """What git stored, not what the files say: its filters may change them on the way."""
    prefix = _git("rev-parse", "--show-prefix").rstrip("\n")
    fields = _git("diff-tree", "-r", "-z", "--no-renames", head, tree).split("\0")
    changes = dict(zip(fields[1::2], fields[::2], strict=False))  # path: ":mode mode oid oid X"
    problems = _close_problems(tid, lambda rel: _in_tree(tree, rel))
    if set(changes) != {f"{prefix}{rel}" for rel in close_files(tid)}:
        problems.append(
            Refusal(
                f"git does not see the three files of the close of {tid} as changed",
                "look at .gitattributes and core.autocrlf, and run it again",
            )
        )
    problems += [
        Refusal(f"{path} is not a plain file for git", f"chmod 644 {path}, and run it again")
        for path, row in changes.items()
        if row.split()[1] != "100644"
    ]
    if problems:
        raise Refused(*problems)


def _commit_close(tid: str, branch: str) -> None:
    """Commit the three files and nothing else of the index or the tree. The commit is made
    from its own index and without hooks, so it cannot have anything else, and <branch>
    moves to it in one step, whatever HEAD is by then: a crash leaves all of it or nothing."""
    files = close_files(tid)
    ref = f"refs/heads/{branch}"
    head = _git("rev-parse", ref).strip()
    signed = registry._git("config", "--type=bool", "commit.gpgsign").stdout.strip() == "true"
    with tempfile.TemporaryDirectory() as folder:
        index = f"{folder}/index"
        _git("read-tree", head, index=index)
        _git("add", "--", *files, index=index)
        tree = _git("write-tree", index=index).strip()
    _require_exact(tid, head, tree)
    message = f"chore(parallel): close task {tid} [{tid}]"
    sign = ("-S",) if signed else ()
    made = _git("commit-tree", *sign, "-p", head, "-m", message, tree).strip()
    _require_on(branch)
    _git("add", "--", *files)  # the index of the worktree, before HEAD has them
    _git("update-ref", "-m", f"commit: {message}", ref, made, head)


def commit_close(tid: str, branch: str) -> None:
    """Commit the approved close of <tid> on <branch>, unless HEAD already has it. The rules
    of the pair are of `publish`: a task that runs alone (_orchestrate_finish.py) has none."""
    problems = _close_problems(tid, _verdict_file)
    if problems:
        raise Refused(*problems)
    if not _nothing_new(tid):
        _commit_close(tid, branch)


def publish(tid: str, found: Registry) -> str:
    branch = _require_mine(found, tid).branch
    commit_close(tid, branch)
    say("OK", f"parallel: the close of {tid} is committed")
    if _parallel_task._file(tid).exists():
        # The gate gives the claim back; it died before. A failure is said, and the next run
        # tries again: the close stands.
        _parallel_task.main(["release", tid])
    return tid if _config.load(Path.cwd()).auto_pr else ""


# ── what GitHub says ─────────────────────────────────────────────────────────


def _shown(number: int) -> dict[str, object]:
    fields = ("state", "headRefName", "isCrossRepository")
    out = _issue.gh("pr", "view", str(number), "--json", ",".join(fields))
    shown = registry._object(json.loads(out), list(fields), f"PR #{number}")
    if shown["state"] not in ("OPEN", "CLOSED", "MERGED"):
        raise _parallel.ParallelError(f"gh pr view does not say whether PR #{number} is open")
    return shown


def _open_number(branch: str, pr: PullRequest | None) -> int:
    """The number of the open PR of <branch>, 0 when it has none. The one that <pr> names
    is asked for by its number: a list may be late to show it, or full of older ones."""
    if pr and pr.number:
        shown = _shown(pr.number)
        if (shown["headRefName"], shown["isCrossRepository"]) != (branch, False):
            raise _parallel.ParallelError(
                f"PR #{pr.number} is not of {branch} for gh: is it on the repository of origin?"
            )
        if shown["state"] == "OPEN":
            return pr.number
    fields = ("--json", "number,isCrossRepository")
    out = _issue.gh("pr", "list", "--head", branch, "--state", "open", *fields)
    rows = json.loads(out.strip() or "null")
    if not isinstance(rows, list):
        raise _parallel.ParallelError(f"gh pr list does not say which PRs {branch} has")
    # A branch of the same name in a fork is another one.
    return next((int(row["number"]) for row in rows if not row["isCrossRepository"]), 0)


# What this worktree knows of the PR of its pending reservation, before origin does: no
# note, gh was not asked to create it; 0, it was; else the number that gh said, which may
# show that the PR is open and never that it ended.


def _note(line: str) -> Path:
    path = registry._intent_path(line)
    return path.with_name(f"{path.name}.number")


def _write_note(line: str, number: int) -> None:
    path = _note(line)
    tmp = path.with_name(f"{path.name}.tmp")
    tmp.write_text(str(number), "utf-8")
    tmp.replace(path)


def _noted(line: str) -> int:
    path = _note(line)
    return int(path.read_text("utf-8")) if path.exists() else 0


def _noted_open(line: str, branch: str) -> int:
    """The noted number, 0 unless GitHub shows it as an open PR of <branch>."""
    number = _noted(line)
    if not number:
        return 0
    mine = {"state": "OPEN", "headRefName": branch, "isCrossRepository": False}
    return number if _shown(number) == mine else 0


def _own_open(line: str, pr: PullRequest) -> int:
    """The number of the open PR of <pr>, the reservation of <line>; 0 when none is seen."""
    if pr.state != "pending":
        return _open_number(pr.branch, pr)
    try:
        noted = _noted_open(line, pr.branch)
    except _issue.IssueError as exc:
        return _listed_as_noted(line, pr, exc)
    return noted or _open_number(pr.branch, pr)


def _listed_as_noted(line: str, pr: PullRequest, why: _issue.IssueError) -> int:
    """The noted PR does not load: the list may show it, and no other in its place."""
    noted, listed = _noted(line), _open_number(pr.branch, pr)
    if listed == noted:
        return listed
    if listed:
        raise Refused(
            Refusal(
                f"gh said that the PR of {line} is #{noted}, and GitHub lists #{listed}",
                f"look at both in GitHub, and run it again or say the right one: "
                f"_parallel_publish.py seen {line} <number>",
            )
        ) from why
    if "Could not resolve to a PullRequest" not in str(why):
        raise why
    return 0  # there is no such PR, or not yet


def _is_over(pr: PullRequest) -> bool:
    """Whether a reservation with no open PR ended. An `open` one did: its own PR says so.
    A `pending` one has no number and what GitHub shows may be older, so only its line
    closed in origin/main proves it (the caller refreshed it)."""
    return pr.state == "open" or _parallel.closed_in_main(pr.id)


def _others(found: Registry, line: str) -> list[tuple[Line, PullRequest | None]]:
    """Whoever else may have the PR of the pair, with the one that the registry says."""
    return [
        (other, found.pr if found.pr and found.pr.id == other.id else None)
        for other in found.members
        if other.id != line
    ]


def _other_open(found: Registry, line: str) -> Line | None:
    """Which of the others has an open PR, None when none is seen."""
    return next(
        (
            other
            for other, pr in _others(found, line)
            if _open_number(pr.branch if pr else other.branch, pr)
        ),
        None,
    )


def _other_pr(found: Registry, line: str, has_it: Line | None) -> list[Refusal]:
    """Why the only PR of the pair is not free for <line>. <has_it> is _other_open, asked
    before origin/main was refreshed."""
    if has_it:
        return [
            Refusal(
                f"{has_it.id} ({has_it.owner}) has the open PR of the pair",
                "merge or close it first",
            )
        ]
    return [
        Refusal(
            f"{other.id} ({other.owner}) is publishing the PR of the pair, and GitHub does "
            "not show it yet",
            f"{other.owner} runs {GATES} pr {other.id} again, or gives it up: "
            f"_parallel_publish.py drop {other.id}",
        )
        for other, pr in _others(found, line)
        if pr and not _is_over(pr)
    ]


def _mark_open(found: Registry, line: str, seen: PullRequest, number: int) -> None:
    """The PR of the reservation of <line> that was <seen> is open."""

    def change(current: Registry) -> Registry:
        now = replace(seen, state="open", number=number)
        return replace(current, pr=now) if current.pr == seen else current

    registry.update(found.place_of(line), "opened", change)


# ── ready ────────────────────────────────────────────────────────────────────


def _require_unfinished(line: str) -> None:
    if _parallel.closed_in_main(line):
        raise Refused(
            Refusal(f"{line} is closed in {_issue.BASE}", "there is nothing left to publish")
        )


def _require_all_done(iid: str) -> None:
    """An issue has no close gate: its PR is due once every subtask is done in what is pushed.
    Opened before, it would take the only PR of the pair and drop the claim."""
    plan = json.loads(_git("show", f"HEAD:./{_issue.FEATURES}"))
    leaves = [leaf for leaf in _harness.leaves(plan) if leaf["issue"] == iid]
    open_ones = [f"{leaf['id']} {leaf['status']}" for leaf in leaves if leaf["status"] != "done"]
    if open_ones or not leaves:
        why = f"has open subtasks ({', '.join(open_ones)})" if leaves else "has no subtasks"
        raise Refused(Refusal(f"{iid} {why} in HEAD", "close every subtask first"))


def _require_main_inside(line: str) -> None:
    main = f"refs/remotes/{_issue.BASE}"
    if registry._git("merge-base", "--is-ancestor", main, "HEAD").returncode != 0:
        raise Refused(
            Refusal(
                f"HEAD does not have {_issue.BASE}",
                f"make parallel-update in the worktree of {line}",
            )
        )


def _reservation(line: str, head: str) -> registry.Change:
    """main is looked at again after GitHub, every time: the PR that has just ended, of
    either line, may have been merged since."""

    def change(found: Registry) -> Registry:
        entry = _require_mine(found, line)
        theirs = _other_open(found, line)
        mine = found.pr if found.pr and found.pr.id == line else None
        number = _own_open(line, mine) if mine else _open_number(entry.branch, None)
        pair._refresh_main()
        _require_unfinished(line)
        _require_main_inside(line)
        data = _parallel.published_data(line)
        problems = [*close_lock_problems(line, found), *pair.clashes(data, found)]
        problems += _other_pr(found, line, theirs)
        if problems:
            raise Refused(*problems)
        state = "open" if number else "pending"
        pr = PullRequest(line, entry.token, entry.branch, head, state, number or None)
        return replace(found.with_line(pair._with_data(entry, data)), pr=pr)

    return change


def ready(line: str, found: Registry) -> str:
    entry = _require_mine(found, line)
    pair._refresh_main()
    _require_unfinished(line)
    if entry.kind == "task":
        _require_committed(line)
    else:
        _require_all_done(line)
    _require_main_inside(line)
    head = _git("rev-parse", "HEAD").strip()
    if found.pr is None or (found.pr.id, found.pr.state) != (line, "pending"):
        _note(line).unlink(missing_ok=True)  # of a reservation that ended
    made = registry.update(found.place_of(line), "publish", _reservation(line, head))
    if made is None or made.registry.pr is None:
        raise RegistryError("the reservation is not in origin", "run it again")
    say("OK", f"parallel: the PR of the pair is for {line} ({head[:10]})")
    return f"{head} {made.registry.pr.state}"


# ── opened, drop ─────────────────────────────────────────────────────────────


def _own_pr(found: Registry, line: str) -> PullRequest:
    if found.pr is None or found.pr.id != line:
        raise RegistryError(
            f"the PR of the pair is not reserved for {line}", f"run {GATES} pr {line}"
        )
    return found.pr


def creating(line: str, found: Registry) -> str:
    _require_mine(found, line)
    if _own_pr(found, line).state == "pending" and not _note(line).exists():
        _write_note(line, 0)
    return ""


def opened(line: str, found: Registry) -> str:
    _require_mine(found, line)
    pr = _own_pr(found, line)
    number = _own_open(line, pr)
    if not number:
        raise Refused(
            Refusal(f"GitHub shows no open PR of {line} yet", f"run {GATES} pr {line} again")
        )
    _mark_open(found, line, pr, number)
    return ""


def seen(line: str, found: Registry, number: int) -> str:
    """<number> is noted already (_answer): origin or GitHub may be down here."""
    _require_mine(found, line)
    pr = _own_pr(found, line)
    if _noted_open(line, pr.branch) != number:
        raise Refused(
            Refusal(f"#{number} is not an open PR of {pr.branch}", "look at it in GitHub")
        )
    _mark_open(found, line, pr, number)
    return ""


def drop(line: str, found: Registry, none: bool = False) -> str:
    """<none>: a person looked at GitHub, and there is no PR of this reservation."""
    _require_mine(found, line)
    if found.pr is None:
        return ""
    pr = _own_pr(found, line)
    number = _own_open(line, pr)
    if number:
        _mark_open(found, line, pr, number)
        raise Refused(Refusal(f"the PR of {line} is open", "merge or close it"))
    if pr.state == "pending" and _note(line).exists() and not none:
        raise Refused(
            Refusal(
                f"gh was asked to create the PR of {line}, and GitHub may not show it yet",
                f"run {GATES} pr {line} again; or, if you see no PR of {pr.branch} in GitHub: "
                f"_parallel_publish.py drop {line} none",
            )
        )

    def change(current: Registry) -> Registry:
        if current.pr is None:
            return current
        if current.pr != pr:
            raise RegistryError("the PR of the pair changed meanwhile", "run it again")
        return replace(current, pr=None)

    registry.update(found.place_of(line), "drop", change)
    say("OK", f"parallel: the PR of the pair is free ({line} made none)")
    return ""


# ── command line ─────────────────────────────────────────────────────────────

COMMANDS: dict[str, Callable[[str, Registry], str]] = {
    "publish": publish,
    "ready": ready,
    "creating": creating,
    "opened": opened,
    "drop": drop,
    "drop none": lambda line, found: drop(line, found, none=True),
}


def _require_not_theirs(found: Registry, line: str) -> None:
    """A line outside the pair does not take the branch of one of its lines with it."""
    branch = _git("branch", "--show-current").strip()
    for entry in found.members:
        if entry.branch == branch:
            raise Refused(
                Refusal(f"{branch} is the branch of {entry.id}, not of {line}", "name that line")
            )


def _answer(name: str, line: str, more: str) -> str:
    has_token = bool(registry._load(line).token) if _parallel._has_origin() else False
    if name == "publish" and not has_token:  # never in a pair: the usual close, no network
        return ""
    with _attempt(line) if has_token else contextlib.nullcontext():
        if name == "seen" and has_token:  # before origin or GitHub is asked for anything
            _write_note(line, int(more))
        found = _registry_now()
        if found is None:
            return ""
        if name == "ready":
            _require_on(more)
        if found.member(line) is None:
            _require_not_theirs(found, line)
            pair.require_not_given_up(found, line)
            return ""
        if name == "seen":
            return seen(line, found, int(more))
        return COMMANDS["drop none" if (name, more) == ("drop", "none") else name](line, found)


LINE = r"(?:\d+\.\d+|ISS-\d+)"
RE_COMMAND = re.compile(
    rf"publish \d+\.\d+|ready {LINE}(?: \S+)?|(?:creating|opened) {LINE}"
    rf"|seen {LINE} [1-9]\d*|drop {LINE}(?: none)?"
)


def main(argv: list[str]) -> int:
    if RE_COMMAND.fullmatch(" ".join(argv)) is None:
        print(
            "usage: _parallel_publish.py publish <N.M>\n"
            "       _parallel_publish.py ready <N.M|ISS-n> [<branch>]\n"
            "       _parallel_publish.py creating|opened <N.M|ISS-n>\n"
            "       _parallel_publish.py seen <N.M|ISS-n> <number>\n"
            "       _parallel_publish.py drop <N.M|ISS-n> [none]",
            file=sys.stderr,
        )
        return 2
    answer = ""

    def command() -> int:
        nonlocal answer
        answer = _answer(argv[0], argv[1], "".join(argv[2:]))
        return 0

    with contextlib.redirect_stdout(sys.stderr):
        rc = _parallel.refusing(command)
    if answer:
        print(answer)
    return rc


if __name__ == "__main__":
    # Every git below, also those of the other modules: the history that other clones see.
    os.environ.update(GIT_NO_REPLACE_OBJECTS="1", GIT_GRAFT_FILE=os.devnull)
    raise SystemExit(main(sys.argv[1:]))
