#!/usr/bin/env python3
"""The registry of the pair of parallel lines in origin (docs: parallel design, §1).

A library: `_parallel.py check` and `_parallel_pair.py` use it. The registry is one ref of
origin, `refs/harness/parallel`, that names an annotated tag object whose message is a JSON
object (`Registry`). It is outside `refs/tags/` so that no ordinary fetch copies it and no
`git push --tags` can bring a released pair back. What origin has is the truth: a clone
keeps its last copy under another name (CACHE), which nothing decides on.

  read()                        what origin has now; None only when origin says there is none
  is_mine(entry)                whether this worktree has the token of <entry>
  taken_over(line)              the state of the entry this worktree took with its token
  intend(entry, step)           save that <step> is about <entry>, before other effects
  forget_old(entry, step)       whether an unanswered <step> was about another attempt
  adopt(name, token), forget    this worktree has, or no longer has, the token of an interrupt
  begin(line)                   the token of this clone for <line>, saved before it is used
  create(line, registry)        register a pair; refused when there is one
  update(line, step, change)    change the entry of <line>, or delete the registry

Every write is a compare-and-swap: the push carries the object id that was read as its
lease, so origin takes it only if nothing changed meanwhile. A write that loses reads
again and recomputes, ATTEMPTS times at most. Before each push the intent (token, step,
lease, target) is saved in `git rev-parse --git-path harness-parallel-<line>`: after a
crash or a lost answer, running the same step again finds what origin already has. One
operation at a time on a line of this worktree (a lock file next to the intent).

Whatever cannot be read (origin unreachable, unreadable message, unknown version, broken
intent) raises RegistryError: it never means that there is no registry.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import subprocess
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

NAME = "harness/parallel"
REF = f"refs/{NAME}"
CACHE = "refs/harness/cache/parallel"
MAIN = "refs/heads/main"
VERSION = 2
ATTEMPTS = 3
# An annotated tag always names a tagger: never the person, whose git identity has an email.
TAGGER = "harness <harness@localhost>"
MACHINE_ID_FILES: tuple[Path, ...] = (
    Path("/etc/machine-id"),
    Path("/var/lib/dbus/machine-id"),
)

STATES = ("provisional", "active", "reserved", "abandoned")
HOSTLESS = ("reserved", "abandoned")  # a reserved line has no machine until its join
PR_STATES = ("pending", "open")

RE_LINE = re.compile(r"\d+\.\d+|ISS-\d+")
RE_ISSUE = re.compile(r"ISS-\d+")
RE_PHASE = re.compile(r"\d+")
RE_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
RE_TOKEN = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
RE_OWNER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*(?:\[bot\])?")  # a GitHub login, so no email
RE_HOST = re.compile(r"[0-9a-f]{12}")
RE_BRANCH = re.compile(r"(?!-)[^\s~^:?*\[\\\x00-\x1f\x7f]+")
RE_GITHUB = re.compile(
    r"(?:(?:https?://(?:[^@/]*@)?|ssh://git@)(?:ssh\.)?github\.com(?::\d+)?/+|git@github\.com:/*)"
    r"([^/]+/[^/]+?)(?:\.git)?/*",
    re.IGNORECASE,
)
RE_HTTP_USER = re.compile(r"^(https?://)[^@/]*@")
RE_MACHINE_ID = re.compile(r"[0-9a-f]{32}")


class RegistryError(Exception):
    """A refusal, as the gates print it: `[FAIL] parallel: <reason> → <what to do>`."""

    def __init__(self, reason: str, action: str) -> None:
        self.reason = " ".join(reason.split())
        self.action = action
        super().__init__(f"parallel: {self.reason} → {action}")


# ── the message ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Interrupt:
    """The `now` issue that works in the place of a task, which waits for it (D5)."""

    id: str
    branch: str
    token: str  # the unique part of the token of its claim: this very attempt
    files: tuple[str, ...] = ()
    context: tuple[str, ...] = ()
    depends: tuple[str, ...] = ()
    leaving: bool = False  # somebody gives it up: from here on it writes nothing more


@dataclass(frozen=True)
class Line:
    """The entry of one line. Paths are relative to the project."""

    kind: str  # task | issue
    id: str
    branch: str
    owner: str  # GitHub login
    host: str | None  # host_id() of its machine; None until the join of a reserved line
    token: str  # only the clone that saved it changes this entry
    files: tuple[str, ...] = ()
    context: tuple[str, ...] = ()
    depends: tuple[str, ...] = ()
    state: str = "active"
    interrupt: Interrupt | None = None  # what pauses it, only a task that is active


@dataclass(frozen=True)
class PullRequest:
    """The only open PR of the pair."""

    id: str
    token: str
    branch: str
    head: str  # the commit its line reserved it for
    state: str
    number: int | None = None  # which PR of GitHub it is, once it is open


@dataclass(frozen=True)
class Registry:
    phase: str
    base: str  # a commit of origin/main
    lines: tuple[Line, Line]
    pr: PullRequest | None = None
    at: str = ""  # set by every write

    def line(self, name: str) -> Line | None:
        return next((line for line in self.lines if line.id == name), None)

    def with_line(self, entry: Line) -> Registry:
        """The same pair with <entry> in the place of the line of its id. Of an interrupt
        (`member`), only its footprint changes."""
        paused = self.paused_by(entry.id)
        if paused and paused.interrupt:
            now = replace(
                paused.interrupt, files=entry.files, context=entry.context, depends=entry.depends
            )
            entry = replace(paused, interrupt=now)
        first, second = (entry if line.id == entry.id else line for line in self.lines)
        return replace(self, lines=(first, second))

    def paused_by(self, name: str) -> Line | None:
        """The task that waits for the issue <name>."""
        return next((e for e in self.lines if e.interrupt and e.interrupt.id == name), None)

    @property
    def members(self) -> tuple[Line, ...]:
        """Whoever holds files here: the two lines, and what pauses one, seen as a line."""
        return (*self.lines, *(_as_line(line) for line in self.lines if line.interrupt))

    def member(self, name: str) -> Line | None:
        return next((entry for entry in self.members if entry.id == name), None)

    def place_of(self, name: str) -> str:
        """The line whose entry says <name>: itself, or the task that it pauses."""
        paused = self.paused_by(name)
        return paused.id if paused else name

    @property
    def pair(self) -> str:
        """What no update can change: two registries that differ here are two pairs."""
        return " ".join((self.phase, self.base, *sorted(line.id for line in self.lines)))

    def __str__(self) -> str:
        return ", ".join(f"{line.id} {line.owner}" for line in self.lines)


def _as_line(paused: Line) -> Line:
    found = paused.interrupt
    assert found
    return Line(
        kind="issue",
        id=found.id,
        branch=found.branch,
        owner=paused.owner,
        host=paused.host,
        token=found.token,
        files=found.files,
        context=found.context,
        depends=found.depends,
        state=paused.state,
    )


@dataclass(frozen=True)
class Snapshot:
    """The registry and the tag object it was read from: the lease of the next write."""

    oid: str
    registry: Registry


Change = Callable[[Registry], Registry | None]


def _payload(registry: Registry) -> dict[str, Any]:
    data = {"v": VERSION, **asdict(registry)}
    for line in data["lines"]:
        for holder in (line, line["interrupt"] or {}):
            for name in {"files", "context", "depends"} & holder.keys():
                holder[name] = sorted(set(holder[name]))
    return data


def _object(data: object, names: list[str], what: str) -> dict[str, Any]:
    """Exactly these fields: one this version does not know would be lost on writing."""
    if not isinstance(data, dict) or sorted(data) != sorted(names):
        raise ValueError(f"{what} does not have the fields {', '.join(names)}")
    return data


def _text(data: dict[str, Any], name: str, pattern: re.Pattern[str]) -> str:
    value = data[name]
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"bad {name}: {value!r}")
    return value


def _choice(data: dict[str, Any], name: str, known: tuple[str, ...]) -> str:
    value = data[name]
    if value not in known:
        raise ValueError(f"bad {name}: {value!r}")
    return str(value)


def _texts(data: dict[str, Any], name: str) -> tuple[str, ...]:
    values = data[name]
    if not isinstance(values, list) or not all(isinstance(v, str) and v for v in values):
        raise ValueError(f"{name} is not a list of texts")
    return tuple(values)


def _parse_interrupt(raw: object, line: str, state: str) -> Interrupt | None:
    if raw is None:
        return None
    data = _object(raw, list(Interrupt.__dataclass_fields__), f"the interrupt of {line}")
    if line.startswith("ISS-") or state != "active":
        raise ValueError(f"{line} is {state} and has an interrupt: only an active task has one")
    if not isinstance(data["leaving"], bool):
        raise ValueError(f"leaving of the interrupt of {line} is not true or false")
    return Interrupt(
        leaving=data["leaving"],
        id=_text(data, "id", RE_ISSUE),
        branch=_text(data, "branch", RE_BRANCH),
        token=_text(data, "token", RE_TOKEN),
        files=_texts(data, "files"),
        context=_texts(data, "context"),
        depends=_texts(data, "depends"),
    )


def _parse_line(raw: object) -> Line:
    data = _object(raw, list(Line.__dataclass_fields__), "a line")
    name = _text(data, "id", RE_LINE)
    if data["kind"] != ("issue" if name.startswith("ISS-") else "task"):
        raise ValueError(f"bad kind of {name}: {data['kind']!r}")
    state = _choice(data, "state", STATES)
    host = None if data["host"] is None else _text(data, "host", RE_HOST)
    if (host is None and state not in HOSTLESS) or (host and state == "reserved"):
        raise ValueError(f"bad host of {name}, which is {state}: {host}")
    return Line(
        kind=data["kind"],
        id=name,
        branch=_text(data, "branch", RE_BRANCH),
        owner=_text(data, "owner", RE_OWNER),
        host=host,
        token=_text(data, "token", RE_TOKEN),
        files=_texts(data, "files"),
        context=_texts(data, "context"),
        depends=_texts(data, "depends"),
        state=state,
        interrupt=_parse_interrupt(data["interrupt"], name, state),
    )


def _parse_lines(raw: object) -> tuple[Line, Line]:
    if not isinstance(raw, list) or len(raw) != 2:
        raise ValueError("it does not have two lines")
    first, second = _parse_line(raw[0]), _parse_line(raw[1])
    found: list[Line | Interrupt] = [first, second]
    found += [line.interrupt for line in (first, second) if line.interrupt]
    if len(found) > 3:
        raise ValueError("its two lines have an interrupt")
    columns = zip(*((entry.id, entry.token, entry.branch) for entry in found), strict=True)
    if any(len(set(column)) < len(found) for column in columns):
        raise ValueError("two of its lines are the same")
    return first, second


def _names(lines: tuple[Line, Line]) -> tuple[str, ...]:
    return tuple(e.id for line in lines for e in (line, line.interrupt) if e)


def _parse_pr(raw: object, lines: tuple[Line, Line]) -> PullRequest | None:
    if raw is None:
        return None
    data = _object(raw, list(PullRequest.__dataclass_fields__), "pr")
    number = data["number"]
    if number is not None and (type(number) is not int or number < 1):
        raise ValueError(f"bad number: {number!r}")
    if (number is None) != (data["state"] == "pending"):
        raise ValueError(f"bad number of a pr that is {data['state']}: {number!r}")
    return PullRequest(
        id=_choice(data, "id", _names(lines)),
        token=_text(data, "token", RE_TOKEN),
        branch=_text(data, "branch", RE_BRANCH),
        head=_text(data, "head", RE_COMMIT),
        state=_choice(data, "state", PR_STATES),
        number=number,
    )


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("it repeats a field")
    return data


def _parse(text: str) -> Registry:
    """Raises ValueError (or TypeError) on anything that is not a whole registry."""
    data = json.loads(text, object_pairs_hook=_unique)
    if isinstance(data, dict) and data.get("v", VERSION) != VERSION:
        raise ValueError(f"it has version {data['v']!r}: update the harness on this machine")
    data = _object(data, ["v", *Registry.__dataclass_fields__], "it")
    if datetime.fromisoformat(data["at"]).tzinfo is None:
        raise ValueError(f"bad at: {data['at']!r}")
    lines = _parse_lines(data["lines"])
    return Registry(
        phase=_text(data, "phase", RE_PHASE),
        base=_text(data, "base", RE_COMMIT),
        lines=lines,
        pr=_parse_pr(data["pr"], lines),
        at=data["at"],
    )


def _same(one: Registry | None, other: Registry | None) -> bool:
    """The same content, whenever it was written."""
    if one is None or other is None:
        return one is other
    return _payload(replace(one, at="")) == _payload(replace(other, at=""))


def host_id() -> str:
    """This machine, without its name: the first 12 digits of sha256(machine-id)."""
    for path in MACHINE_ID_FILES:
        try:
            raw = path.read_text("utf-8").strip()
        except (OSError, ValueError):
            continue
        if RE_MACHINE_ID.fullmatch(raw):
            return hashlib.sha256(raw.encode()).hexdigest()[:12]
    raise RegistryError(
        f"this machine has no machine-id ({MACHINE_ID_FILES[0]})",
        "create it (systemd-machine-id-setup) and retry",
    )


# ── git ──────────────────────────────────────────────────────────────────────


def _git(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """Objects as they are: a local `git replace` must not change what origin has."""
    return subprocess.run(
        ["git", *args],
        input=stdin,
        capture_output=True,
        check=False,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "LC_ALL": "C", "GIT_NO_REPLACE_OBJECTS": "1"},
    )


def _remote_oid(name: str = REF) -> str:
    """What the ref is in origin, "" when origin answers that there is none."""
    res = _git("ls-remote", "origin", name)
    if res.returncode != 0:
        raise RegistryError(
            f"cannot reach origin: {res.stderr}", "check the connection and run it again"
        )
    rows = (row.partition("\t") for row in res.stdout.splitlines())
    return next((oid for oid, _, ref in rows if ref == name), "")


def _address(url: str) -> str:
    """The repository a remote URL names, without passwords, so it can be printed. On
    GitHub, https and ssh name the same one; on any other server only the same text does
    (a path may start at the root or at the home of the user)."""
    found = RE_GITHUB.fullmatch(url)
    if found:
        return f"https://github.com/{found.group(1)}".lower()
    return RE_HTTP_USER.sub(r"\1", url)


def _require_one_origin() -> None:
    """What is read and what is written must be one repository: the lease protects nothing
    in another one."""
    read_from, push_to = (
        _git("remote", "get-url", *which, "origin") for which in ((), ("--push", "--all"))
    )
    if read_from.returncode or push_to.returncode:
        raise RegistryError(f"origin has no address: {read_from.stderr}", "set it and retry")
    source = _address(read_from.stdout.strip())
    others = {_address(url) for url in push_to.stdout.splitlines()} - {source}
    if others:
        raise RegistryError(
            f"origin is read from {source} but pushes go to {', '.join(sorted(others))}",
            "use one repository for both (git remote set-url --push origin) and retry",
        )


def _fetch() -> subprocess.CompletedProcess[str]:
    """Bring the registry to CACHE, and nothing else."""
    quiet = ("--quiet", "--no-tags", "--no-prune", "--no-write-fetch-head")
    return _git("fetch", *quiet, "--no-recurse-submodules", "origin", f"+{REF}:{CACHE}")


def _cache(oid: str) -> None:
    """Best effort: nothing decides on the copy, and the next read makes it again."""
    _git(*(("update-ref", CACHE, oid) if oid else ("update-ref", "-d", CACHE)))


def read() -> Snapshot | None:
    """The registry in origin now, None when origin says that there is none."""
    problem = ""
    for _ in range(ATTEMPTS):
        oid = _remote_oid()
        if not oid:
            _cache("")
            return None
        fetched = _fetch()
        tag = _git("cat-file", "tag", oid)
        if fetched.returncode == 0 and tag.returncode == 0:
            return Snapshot(oid, _read_message(tag.stdout))
        problem = fetched.stderr or tag.stderr  # it moved after being listed, or is no tag
    raise RegistryError(f"cannot read the registry in origin: {problem}", "run it again")


def _parse_tag(tag: str) -> Registry:
    if not tag.isascii():  # never written so: a path could have been misread
        raise ValueError("it is not ASCII")
    head, _, body = tag.partition("\n\n")
    registry = _parse(body)
    if not head.startswith(_tag_head(registry.base)):
        raise ValueError(f"its tag is not {NAME} on its base {registry.base}")
    return registry


def _tag_head(base: str) -> str:
    return f"object {base}\ntype commit\ntag {NAME}\n"


def _read_message(tag: str) -> Registry:
    try:
        return _parse_tag(tag)
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise RegistryError(
            f"the registry in origin cannot be read: {exc}",
            f"nothing is free until {REF} is readable: ask who wrote it",
        ) from exc


def _require_in_main(base: str) -> None:
    """The tag takes its base to origin with it: it must not be an unpushed commit. The
    main that counts is the one origin has now, not the copy of this clone."""
    main = _remote_oid(MAIN)
    if not main or _git("merge-base", "--is-ancestor", base, main).returncode != 0:
        raise RegistryError(f"base {base} is not in origin/main", "run git fetch origin and retry")


def _make_tag(registry: Registry) -> Snapshot:
    """A tag object in this clone, under no ref yet. Only what `read` accepts is written."""
    now = datetime.now(UTC)
    text = json.dumps(_payload(replace(registry, at=now.isoformat(timespec="seconds"))))
    try:
        written = _parse(text)
    except (ValueError, TypeError, KeyError) as exc:
        raise RegistryError(f"the registry to write is not valid: {exc}", "fix it") from exc
    tagger = f"tagger {TAGGER} {int(now.timestamp())} +0000\n"
    res = _git("mktag", stdin=f"{_tag_head(written.base)}{tagger}\n{text}\n")
    if res.returncode != 0:
        raise RegistryError(f"git mktag failed: {res.stderr}", "run git fetch origin and retry")
    return Snapshot(res.stdout.strip(), written)


def _push(lease: str, target: str) -> subprocess.CompletedProcess[str]:
    """Origin moves from <lease> to <target> or stays as it is ("" = no registry)."""
    only = ("--quiet", "--no-follow-tags", "--no-recurse-submodules")
    return _git("push", *only, f"--force-with-lease={REF}:{lease}", "origin", f"{target}:{REF}")


# ── the intent of this clone ─────────────────────────────────────────────────


@dataclass(frozen=True)
class Pending:
    """A push that was about to be made: nobody knows yet whether it landed."""

    step: str
    lease: str  # "" creates the registry
    target: str  # "" deletes it
    pair: str  # Registry.pair of what it deletes or writes
    took: str  # the token it replaces, "" when it leaves the token as it is
    seen: str  # the token its line had in <lease>: which attempt it was about
    state: str  # and the state it had


@dataclass(frozen=True)
class Intent:
    token: str = ""  # "" when this clone acts on a line that is not its own
    pending: Pending | None = None
    published: bool = False  # origin is known to have had the token
    over: str = ""  # the state of the entry it took with the token, "" if it created it


def _intent_path(line: str) -> Path:
    if not RE_LINE.fullmatch(line):
        raise RegistryError(f"{line!r} is not a line", "name a task (1.3) or an issue (ISS-14)")
    res = _git("rev-parse", "--git-path", f"harness-parallel-{line}")
    if res.returncode != 0:
        raise RegistryError(f"this is not a git repository: {res.stderr}", "run it in the project")
    return Path(res.stdout.rstrip("\n"))


def _parse_intent(text: str) -> Intent:
    data = _object(json.loads(text), list(Intent.__dataclass_fields__), "it")
    token = "" if data["token"] == "" else _text(data, "token", RE_TOKEN)
    if not isinstance(data["published"], bool):
        raise ValueError(f"bad published: {data['published']!r}")
    over = _choice(data, "over", ("", *STATES))
    if data["pending"] is None:
        return Intent(token, None, data["published"], over)
    raw = _object(data["pending"], list(Pending.__dataclass_fields__), "pending")
    if not all(isinstance(value, str) for value in raw.values()):
        raise ValueError("pending is not made of texts")
    return Intent(token, Pending(**raw), data["published"], over)


def _load(line: str) -> Intent:
    path = _intent_path(line)
    try:
        return _parse_intent(path.read_text("utf-8"))
    except FileNotFoundError:
        return Intent()
    except (OSError, ValueError) as exc:
        raise RegistryError(
            f"cannot read {path}, with the token of {line}: {exc}",
            "restore it; delete it only if the registry in origin does not have this line",
        ) from exc


def is_mine(entry: Line) -> bool:
    """This worktree has the token that <entry> has in origin."""
    return _load(entry.id).token == entry.token


def taken_over(line: str) -> str:
    """The state that the entry of <line> had when this worktree took it, "" when it did
    not take it: it created the pair."""
    return _load(line).over


def forget_old(entry: Line, step: str, done: str) -> bool:
    """Whether the last <step> of this worktree on that line never got its answer and was
    about another attempt or another state, not about <entry> as it is. (<done> is the
    state it leads to: then it landed.) It is forgotten: asked again, it is new."""
    with _lock(entry.id):
        pending = _load(entry.id).pending
        if pending is None or pending.step != step:
            return False
        if entry.token == pending.seen and entry.state in (pending.state, done):
            return False
        _settle(entry.id)
        return True


def intend(entry: Line, step: str) -> None:
    """Save that <step> is about <entry> as it is, before its first effect out of the
    registry: if it dies there, `forget_old` still knows which attempt it was about."""
    with _lock(entry.id):
        intent = _load(entry.id)
        if intent.pending and intent.pending.step == step:
            return  # an earlier run of it, about this same entry
        # A target that no push has: it is neither a delete nor something that can land.
        about = Pending(step, "", "not pushed", "", "", entry.token, entry.state)
        _save(entry.id, replace(intent, pending=about))


def adopt(name: str, token: str) -> None:
    """This worktree has the interrupt <name>, whose <token> was made out of here."""
    with _lock(name):
        _save(name, Intent(token))


def forget(name: str) -> None:
    with _lock(name):
        _intent_path(name).unlink(missing_ok=True)


def _lock(line: str) -> IO[str]:
    """Held until it is closed: the token and the pending push of <line> belong to one
    operation at a time."""
    path = _intent_path(line)
    handle = path.with_name(f"{path.name}.lock").open("w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise RegistryError(
            f"another operation on {line} is running in this worktree", "wait for it and retry"
        ) from exc
    return handle


def _save(line: str, intent: Intent) -> None:
    path = _intent_path(line)
    tmp = path.with_name(f"{path.name}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as out:
            out.write(json.dumps(asdict(intent), indent=2))
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    except OSError as exc:
        raise RegistryError(f"cannot save {path}: {exc}", "fix it and run it again") from exc


def _settle(line: str, gone: bool = False) -> None:
    """Origin has what was wanted: nothing is pending. The token goes with its registry."""
    intent = _load(line)
    if gone or not intent.token:
        _intent_path(line).unlink(missing_ok=True)
    elif intent.pending or not intent.published:
        _save(line, replace(intent, pending=None, published=True))


def begin(line: str) -> str:
    """The token of this clone for a new attempt on <line>, saved before it is used. The
    saved one while origin has it (unless its line was abandoned), or while the entry still
    has the token that a pending push replaces with it. Otherwise a new one: a token that
    may have been in origin and gone never comes back."""
    with _lock(line):
        return _begin(line)


def _begin(line: str) -> str:
    intent = _load(line)
    found = read() if intent.token else None
    entry = found.registry.line(line) if found else None
    if entry:
        if entry.token == intent.token and entry.state != "abandoned":
            _save(line, replace(intent, published=True))
            return intent.token
        if intent.pending and intent.pending.took == entry.token:
            return intent.token
    token = str(uuid.uuid4())
    _save(line, Intent(token))
    return token


# ── writes ───────────────────────────────────────────────────────────────────


def _swap(
    line: str, step: str, wanted: Callable[[Registry | None], Registry | None], seen: str = ""
) -> Snapshot | None:
    """Make origin have what <wanted> computes from what it has, again on every attempt."""
    _require_one_origin()
    made: Snapshot | None = None
    problem = ""
    for attempt in range(ATTEMPTS + 1):  # the last one only looks at what the push did
        before = read()
        current = before.registry if before else None
        if made and _has_entry(current, made.registry, line):
            _settle(line)
            return before
        if _delete_landed(line, step, current, seen):
            _settle(line, gone=True)
            return None
        after = wanted(current)
        if _same(current, after):
            _settle(line)
            return before
        if attempt == ATTEMPTS:
            break
        made, problem = _try(line, step, before, after)
        if not problem:
            return made
    raise RegistryError(
        f"origin does not show the change after {ATTEMPTS} attempts: {problem}", "run it again"
    )


def _has_entry(current: Registry | None, made: Registry, line: str) -> bool:
    """The push that gave no answer did land: another line may have written on top of it."""
    return current is not None and (current.line(line), current.pr) == (made.line(line), made.pr)


def _delete_landed(line: str, step: str, current: Registry | None, seen: str) -> bool:
    """A delete of this step, maybe by a process that died, did land: there is nothing in
    origin, or another pair that is not the one asked for now (<seen>). A later pair of the
    same lines from the same base looks like the deleted one: then it is not said."""
    pending = _load(line).pending
    if pending is None or pending.target or pending.step != step:
        return False
    if current is None:
        return True
    entry = current.line(line)
    return current.pair != pending.pair and not (entry and entry.token == seen)


def _about(line: str, before: Snapshot | None, made: Snapshot | None) -> tuple[str, str, str, str]:
    """`pair`, `took`, `seen` and `state` of the push from <before> to <made>."""
    old, new = (found.registry.line(line) if found else None for found in (before, made))
    took = old.token if old and new and old.token != new.token else ""
    found = made or before
    seen, state = (old.token, old.state) if old else ("", "")
    return found.registry.pair if found else "", took, seen, state


def _try(
    line: str, step: str, before: Snapshot | None, after: Registry | None
) -> tuple[Snapshot | None, str]:
    """One push, with its intent saved first: what was sent, and the problem if origin did
    not say that it has it."""
    if after and before is None:  # an update cannot change it
        _require_in_main(after.base)
    made = _make_tag(after) if after else None
    lease, target = before.oid if before else "", made.oid if made else ""
    pending = Pending(step, lease, target, *_about(line, before, made))
    intent = _load(line)
    over = pending.state if pending.took and intent.token else intent.over
    _save(line, replace(intent, pending=pending, over=over))
    res = _push(lease, target)
    if res.returncode != 0:
        return made, res.stderr.strip() or f"git push ended with {res.returncode}"
    _cache(target)
    _settle(line, gone=made is None)
    return made, ""


def create(line: str, registry: Registry) -> Snapshot:
    """Register the pair, whose <line> has the token `begin` gave. Refused when origin has
    a registry, unless it is this one: an earlier push of ours that landed."""
    with _lock(line):
        return _create(line, registry)


def _create(line: str, registry: Registry) -> Snapshot:
    intent = _load(line)
    token = intent.token
    entry = registry.line(line)
    if not token or entry is None or entry.token != token:
        raise RegistryError(f"the entry of {line} does not have its saved token", "begin again")

    def wanted(current: Registry | None) -> Registry:
        if current is None and intent.published:  # whoever saw its token could change the new one
            raise RegistryError(f"the pair of the token of {line} is over", "begin again")
        if current is None:
            return registry
        mine = current.line(line)
        if mine and mine.token == token and current.pair == registry.pair:
            return current
        raise RegistryError(
            f"a pair is already registered in origin ({current})",
            "wait until both lines are released",
        )

    made = _swap(line, "create", wanted)
    if made is None:
        raise RegistryError("the registry is not in origin", "run it again")
    return made


def update(line: str, step: str, change: Change, seen: str = "") -> Snapshot | None:
    """Change the entry of <line> (and `pr`), or delete the registry when <change> gives
    None. Returns what origin has, None when this step deleted the registry.

    The entry must have the token of this clone or, when given, the one that was <seen> in
    it (a join, or anybody's release). Its token only changes to the one `begin` saved.

    <change> says how the entry has to be. It may run several times, and again after a
    crash that nobody knows how far went: what it makes must be fine for it as a start
    (to be active, accept a line that already is). Its own refusals go through."""

    def wanted(current: Registry | None) -> Registry | None:
        if current is None:
            raise RegistryError("no pair is registered in origin", "start one first")
        intent = _load(line)
        _require_token(current, line, intent, step, seen)
        after = change(current)
        if after is not None:
            _require_only(line, current, after, intent.token)
        return after

    with _lock(line):
        return _swap(line, step, wanted, seen)


def _require_token(current: Registry, line: str, intent: Intent, step: str, seen: str) -> None:
    entry = current.line(line)
    if entry is None:
        raise RegistryError(
            f"{line} is not in the pair registered in origin ({current})", "name one of its lines"
        )
    expected = {seen or intent.token}
    if seen and intent.pending and (intent.pending.step, intent.pending.took) == (step, seen):
        expected.add(intent.token)  # this very step took it from <seen>, and it did land
    if entry.token not in expected:
        raise RegistryError(
            f"the token of {line} ({entry.owner}) in origin is not the expected one",
            "run it in the clone that has the line, or look at the pair again",
        )


def _require_only(line: str, before: Registry, after: Registry, saved: str) -> None:
    """Each line changes its own entry and leaves the other one, and the pair, as it was."""

    def rest(registry: Registry) -> tuple[object, ...]:
        rows = _payload(registry)["lines"]
        return registry.phase, registry.base, [row if row["id"] != line else line for row in rows]

    if rest(before) != rest(after):
        raise RegistryError(f"{line} can change only its own entry", "leave the other line alone")
    old, new = before.line(line), after.line(line)
    if old and new and new.token not in {old.token, saved}:
        raise RegistryError(
            f"the new token of {line} is not the saved one", "take it from begin: it would be lost"
        )
