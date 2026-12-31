#!/usr/bin/env python3
"""The claim of a task at its kickoff (parallel design, §1 and decision D9).

Usage: python3 _parallel_task.py claim <N.M>
       python3 _parallel_task.py release <N.M>
  claim    at the kickoff of a task: write the tag `claim/task-N.M` in origin and list the
           live lines again; if there are more than two, or a pair has that task for another
           worktree, take the claim back and refuse
  release  delete the claim of this clone: when the task closes or is abandoned, also when
           the task is no longer live (its branch gone, its close already in origin/main)

A task in the queue has no branch in origin until its PR, so nobody else can see it: this
claim is how the other machines count it. It follows `claim/ISS-<n>` (see _issue.py): the
token is saved in `<git common dir>/harness-claim-task-<N.M>` (one for all the worktrees
of a clone) before anything is pushed, the push never forces, and what origin has
decides: a lost answer is a claim that landed. The local copy of the tag lives under
refs/harness/, not refs/tags/, so that a later `git push --tags` cannot bring back a released claim.

Without an `origin` remote there is no claim and no error (local mode, as before). Every
refusal is one line: `[FAIL] parallel: <reason> → <action>`; a crash or a refusal is
completed by running the same command again.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import re
import sys
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _config
import _issue
import _parallel
import _parallel_lock
import _parallel_registry as registry
from _parallel import Refusal, Refused
from _status import say

RE_TASK = re.compile(r"\d+\.\d+")
TAGGER = "harness <harness@localhost> 0 +0000"


def _tag(tid: str) -> str:
    return f"{_parallel.CLAIM_PREFIX}task-{tid}"


def _cache(tid: str) -> str:
    return f"refs/harness/claim/task-{tid}"


def _file(tid: str) -> Path:
    """Shared by every worktree of the clone, like its cached tag: one claim per clone."""
    common = (_issue.git("rev-parse", "--path-format=absolute", "--git-common-dir") or "").strip()
    return Path(common or ".git") / f"harness-claim-task-{tid}"


def _load(tid: str) -> str:
    """The token this clone saved for <tid>, "" when it has none."""
    path = _file(tid)
    if not path.exists():
        return ""
    token = _read_token(path)
    if not token:  # the only proof of a claim in origin: never guess it away
        raise Refused(
            Refusal(
                f"{path} is unreadable, so this clone cannot tell if the claim is its own",
                f"restore it, or delete it after checking claim/task-{tid} in origin",
            )
        )
    return token


def _read_token(path: Path) -> str:
    try:
        token = json.loads(path.read_text("utf-8")).get("token", "")
    except (OSError, ValueError, AttributeError):
        return ""
    return token if isinstance(token, str) else ""


def _save(tid: str, token: str, confirmed: bool = False) -> None:
    path = _file(tid)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"token": token, "confirmed": confirmed}), "utf-8")
    tmp.replace(path)


def _confirmed(tid: str) -> bool:
    """True once a run has listed the lines with this claim in place and found room."""
    try:
        return bool(json.loads(_file(tid).read_text("utf-8")).get("confirmed"))
    except (OSError, ValueError, AttributeError) as exc:
        raise Refused(
            Refusal(f"cannot read the state of the claim of task {tid}: {exc}", "retry")
        ) from exc


@contextlib.contextmanager
def _locked(tid: str) -> Iterator[None]:
    """One command at a time per task in this clone (two kickoffs would mint two tokens)."""
    path = _file(tid).with_name(f"harness-claim-task-{tid}.lock")
    with path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _forget(tid: str) -> None:
    """What this clone keeps of the claim: its file and its copy of the tag."""
    _file(tid).unlink(missing_ok=True)
    _issue._run("git", "update-ref", "-d", _cache(tid))


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _reach(*args: str) -> str:
    res = _issue._run("git", *args)
    if res.returncode != 0:
        raise Refused(
            Refusal(
                f"cannot reach origin: {_one_line(res.stderr)}", "check the connection and retry"
            )
        )
    return res.stdout


def _remote(tid: str) -> tuple[str, str] | None:
    """(object id, token) of the claim in origin, None when there is none. An unreachable
    origin is an error, never "no claim"."""
    listed = _reach("ls-remote", "origin", _tag(tid)).split()
    if not listed:
        return None
    _reach("fetch", "-q", "--no-tags", "origin", f"+{_tag(tid)}:{_cache(tid)}")
    body = (_issue.git("cat-file", "-p", _cache(tid)) or "").strip()
    if not body:  # never mistake an unreadable claim for somebody else's
        raise Refused(Refusal(f"cannot read claim/task-{tid} from origin", "retry"))
    return listed[0], body.splitlines()[-1].strip()


def _remote_token(tid: str) -> str | None:
    found = _remote(tid)
    return found[1] if found else None


def _publish(tid: str, token: str) -> None:
    """Push the claim without force: origin takes it only if nobody has that name."""
    # The tag names a blob of its own, not a commit: a plain `git fetch` copies a tag into
    # refs/tags/ only when it names something it downloads, and `git push --tags` would then
    # bring a released claim back. Its text is new every time, and so is the tag: whoever
    # deletes an older claim of this clone (same token) cannot take this one.
    text = f"claim of task {tid} {uuid.uuid4()}\n"
    blob = registry._git("hash-object", "-w", "--stdin", stdin=text)
    head = f"object {blob.stdout.strip()}\ntype blob\ntag claim/task-{tid}\n"
    text = f"{head}tagger {TAGGER}\n\n{token}\n"
    made = registry._git("mktag", stdin=text)
    if made.returncode != 0:
        raise Refused(
            Refusal(f"git mktag failed: {_one_line(made.stderr)}", "run git fetch origin")
        )
    moved = _issue._run("git", "update-ref", _cache(tid), made.stdout.strip())
    if moved.returncode != 0:  # the push would send the old tag in that name
        raise Refused(Refusal(f"git update-ref failed: {_one_line(moved.stderr)}", "retry"))
    res = _issue._run("git", "push", "-q", "origin", f"{_cache(tid)}:{_tag(tid)}")
    if res.returncode != 0 and _remote_token(tid) != token:  # a lost answer is a claim that landed
        _forget(tid)
        raise Refused(
            Refusal(f"the claim of task {tid} was not published: {_one_line(res.stderr)}", "retry")
        )


def _withdraw(tid: str, token: str) -> None:
    """Delete our claim in origin (never another clone's) and forget it here."""
    found = _remote(tid)
    if found and found[1] == token:
        lease = f"--force-with-lease={_tag(tid)}:{found[0]}"  # only the tag we just verified
        res = _issue._run("git", "push", "-q", lease, "origin", f":{_tag(tid)}")
        if res.returncode != 0 and _remote_token(tid) == token:
            raise Refused(
                Refusal(
                    f"the claim of task {tid} could not be deleted: {_one_line(res.stderr)}",
                    f"run it again, or release it: _parallel_task.py release {tid}",
                )
            )
    _forget(tid)


def foreign_claim(line: str, origin: _parallel.Origin) -> list[Refusal]:
    """Another clone has kicked off this task: whoever pairs it would share it with them."""
    oid = origin.refs.get(_tag(line)) if RE_TASK.fullmatch(line) else None
    if not oid:
        return []
    token = _parallel._claim_token(oid)  # only the clone that made it has it
    if token and token == _read_token(_file(line)):
        return []
    return [_claimed_elsewhere(line)]


def _claimed_elsewhere(tid: str) -> Refusal:
    return Refusal(
        f"task {tid} is already claimed in origin by another clone",
        "work on another task, or ask whoever has it to release it",
    )


def _in_the_way(tid: str) -> list[Refusal]:
    """More than two lines, or a pair that has <tid> for another worktree: by identity they
    would count as one line, with two people on it."""
    origin = _parallel.read_origin()
    entry = origin.pair.line(tid) if origin.pair else None
    if entry and (problems := _parallel_lock.member_problems(entry)):
        return problems
    lines = _parallel.live_lines(origin, _parallel.Branches(_config.load(Path.cwd())))
    if len(lines) <= 2:
        return []
    return [
        Refusal(
            f"at most 2 lines per repository: {line} is already open ({', '.join(proofs)})",
            "merge or release it first",
        )
        for line, proofs in sorted(lines.items())
        if line != tid
    ]


def _look(tid: str, token: str) -> list[Refusal]:
    """What our claim cannot live with; it is taken back if that cannot be read."""
    try:
        return _in_the_way(tid)
    except Exception:
        if not _confirmed(tid):
            _withdraw(tid, token)
        raise


def _own_token(tid: str) -> str:
    """The token to claim with: the saved one, or a new one saved before it is used."""
    token = _load(tid)
    if not token:
        token = str(uuid.uuid4())
        _save(tid, token)
    return token


def claim(tid: str) -> int:
    """Claim task <tid>: write, then look. Raises Refused."""
    if not _parallel._has_origin():
        return 0
    with _locked(tid):
        return _claim(tid)


def _claim(tid: str) -> int:
    registry._require_one_origin()
    remote = _remote_token(tid)  # first: an unreachable origin writes nothing here either
    token = _own_token(tid)
    if remote is None:
        _save(tid, token)  # not confirmed: what held its place before is gone from origin
        _publish(tid, token)
    elif remote != token:
        _forget(tid)
        raise Refused(_claimed_elsewhere(tid))
    problems = _look(tid, token)
    if problems:
        if not _confirmed(tid):  # a claim that held its place is not ours to take back here
            _withdraw(tid, token)
        raise Refused(*problems)
    _save(tid, token, confirmed=True)
    say("OK", f"parallel: task {tid} claimed in origin (claim/task-{tid})")
    return 0


def release(tid: str) -> int:
    """Give task <tid> back: its claim, if it is ours. Raises Refused."""
    if not _parallel._has_origin():
        return 0  # the token stays: origin may come back
    with _locked(tid):
        return _release(tid)


def _release(tid: str) -> int:
    registry._require_one_origin()
    token = _load(tid)
    remote = _remote_token(tid)
    if remote is not None and not token:
        raise Refused(
            Refusal(
                f"the claim of task {tid} was not made by this clone",
                "release it from the clone that claimed it",
            )
        )
    _withdraw(tid, token)
    say("OK", f"parallel: task {tid} is released")
    return 0


def claimed(tid: str) -> str:
    """The object id of the claim of <tid> in origin, whoever made it; "" without one."""
    return (_reach("ls-remote", "origin", _tag(tid)).split() or [""])[0]


def give_up(tid: str, seen: str) -> None:
    """Delete the claim of an abandoned task, whoever made it: exactly the one <seen> while
    its attempt was the one given up, never the claim of a newer attempt. Raises Refused."""
    with _locked(tid):
        registry._require_one_origin()
        lease = f"--force-with-lease={_tag(tid)}:{seen}"
        res = _issue._run("git", "push", "-q", lease, "origin", f":{_tag(tid)}")
        now = claimed(tid)
        if res.returncode != 0 and now == seen:
            raise Refused(
                Refusal(
                    f"the claim of task {tid} could not be deleted: {_one_line(res.stderr)}",
                    "run it again",
                )
            )
        token = _parallel._claim_token(seen)  # only the clone that made it has it
        if not now and token and token == _read_token(_file(tid)):
            _forget(tid)


def _command(argv: list[str]) -> Callable[[], int] | None:
    if len(argv) != 2 or not RE_TASK.fullmatch(argv[1]):
        return None
    tid = argv[1]
    if argv[0] == "claim":
        return lambda: claim(tid)
    if argv[0] == "release":
        return lambda: release(tid)
    return None


def main(argv: list[str]) -> int:
    command = _command(argv)
    if command is None:
        print(
            "usage: _parallel_task.py claim <N.M>\n       _parallel_task.py release <N.M>",
            file=sys.stderr,
        )
        return 2
    return _parallel.refusing(command)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
