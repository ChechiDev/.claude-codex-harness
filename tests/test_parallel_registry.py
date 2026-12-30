"""The registry of the pair in origin (step 7a of the parallel design): one annotated
tag object under `refs/harness/parallel`, changed only by compare-and-swap.

Two clones (ana, bea) against a bare origin. Every test that writes ends in `World.holds`,
which checks origin and what each clone reads from it.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any

import _parallel
import _parallel_registry as registry
import pytest
from _parallel_registry import Line, PullRequest, Registry, RegistryError
from conftest import TOOLKIT

REF = "refs/harness/parallel"
CACHE = "refs/harness/cache/parallel"
TAG = "refs/tags/harness/parallel"  # where `git tag` makes it: never the registry
TOKENS = {
    "1.3": "11111111-1111-4111-8111-111111111111",
    "1.5": "22222222-2222-4222-8222-222222222222",
    "new": "33333333-3333-4333-8333-333333333333",
}
HOSTS = {"1.3": "a" * 12, "1.5": "b" * 12}
EMAIL = "someone@private.example"

# `git` whose push can fail, or land and lose the answer; every push is counted.
FAULTY_GIT = """#!/bin/sh
[ "$1" = push ] || exec {git} "$@"
echo push >> "{faults}/pushes"
mode=$(cat "{faults}/mode" 2>/dev/null)
case "$mode" in
  lost) rm "{faults}/mode"; {git} "$@"; echo "fatal: the remote end hung up" >&2; exit 128 ;;
  fail-once) rm "{faults}/mode"; echo "fatal: unable to access origin" >&2; exit 128 ;;
  fail) echo "fatal: unable to access origin" >&2; exit 128 ;;
esac
exec {git} "$@"
"""


class Crash(BaseException):
    """The process dies here: nothing in the code under test may catch it."""


@dataclass
class World:
    origin: Path
    ana: Path
    bea: Path
    faults: Path

    def git(self, where: Path, *args: str, stdin: str | None = None) -> str:
        res = subprocess.run(
            ["git", *args], cwd=where, text=True, capture_output=True, input=stdin, check=False
        )
        assert res.returncode == 0, res.stderr
        return res.stdout.strip()

    @property
    def oid(self) -> str:
        """What origin has, "" when there is no registry."""
        return self.git(self.origin, "for-each-ref", REF, "--format=%(objectname)")

    def body(self) -> dict[str, Any]:
        raw = self.git(self.origin, "cat-file", "tag", self.oid)
        data: dict[str, Any] = json.loads(raw.split("\n\n", 1)[1])
        return data

    def base(self) -> str:
        return self.git(self.origin, "rev-parse", "main")

    def fault(self, mode: str) -> None:
        (self.faults / "mode").write_text(mode)

    def pushes(self) -> int:
        log = self.faults / "pushes"
        return len(log.read_text().splitlines()) if log.exists() else 0

    def put(self, message: str) -> str:
        """Any tag message in origin, as another program would leave it."""
        self.git(self.bea, "tag", "-a", "-f", "harness/parallel", "-m", message, "origin/main")
        self.git(self.bea, "push", "-q", "-f", "origin", f"{TAG}:{REF}")
        self.git(self.bea, "tag", "-d", "harness/parallel")
        return self.oid

    def holds(self, *files: tuple[str, ...]) -> None:
        """Origin has the pair with these files per line (none given: no registry), both
        clones read exactly that, and nothing else changed in origin."""
        refs = self.git(self.origin, "for-each-ref", "--format=%(refname)").splitlines()
        assert refs == ([REF, "refs/heads/main"] if files else ["refs/heads/main"])
        if files:
            assert tuple(tuple(line["files"]) for line in self.body()["lines"]) == files
        for clone in (self.ana, self.bea):
            found = on(clone, registry.read)
            assert (found.oid if found else "") == self.oid
            if found:
                assert tuple(line.files for line in found.registry.lines) == files
            cached = self.git(clone, "for-each-ref", CACHE, "--format=%(objectname)")
            assert cached == self.oid
            assert self.git(clone, "for-each-ref", "refs/tags") == ""
            assert self.git(clone, "status", "--porcelain") == ""


def on[T](clone: Path, action: Callable[[], T]) -> T:
    with contextlib.chdir(clone):
        return action()


def intent_file(clone: Path, line: str) -> Path:
    return clone / ".git" / f"harness-parallel-{line}"


def intent(clone: Path, line: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(intent_file(clone, line).read_text())
    return data


def settled(token: str, over: str = "") -> dict[str, Any]:
    """The intent of a line whose entry in origin is the one of this clone."""
    return {"token": token, "pending": None, "published": True, "over": over}


def give_token(clone: Path, line: str, token: str) -> None:
    intent_file(clone, line).write_text(
        json.dumps({"token": token, "pending": None, "published": False, "over": ""})
    )


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Some One")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", EMAIL)
    found = World(*(tmp_path / name for name in ("origin.git", "ana", "bea", "faults")))
    found.faults.mkdir()
    found.git(tmp_path, "init", "-q", "--bare", "-b", "main", str(found.origin))
    found.git(tmp_path, "clone", "-q", str(found.origin), "ana")
    found.git(found.ana, "switch", "-q", "-C", "main")
    found.git(found.ana, "commit", "-q", "--allow-empty", "-m", "start")
    found.git(found.ana, "push", "-q", "origin", "main")
    found.git(tmp_path, "clone", "-q", str(found.origin), "bea")
    git = shutil.which("git")
    assert git
    (tmp_path / "bin").mkdir()
    script = tmp_path / "bin" / "git"
    script.write_text(FAULTY_GIT.format(git=git, faults=found.faults))
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{script.parent}:{Path(git).parent}", prepend=":")
    return found


def entry(line: str, owner: str, files: tuple[str, ...] = (), **changes: Any) -> Line:
    made = Line(
        kind="issue" if line.startswith("ISS") else "task",
        id=line,
        branch=f"feat/{line}-x",
        owner=owner,
        host=HOSTS.get(line, "c" * 12),
        token=TOKENS.get(line, TOKENS["new"]),
        files=files,
    )
    return replace(made, **changes)


def pair(world: World, **changes: Any) -> Registry:
    made = Registry(
        phase="01",
        base=world.base(),
        lines=(entry("1.3", "ana", ("a0",)), entry("1.5", "bea", ("b0",))),
    )
    return replace(made, **changes)


@pytest.fixture
def paired(world: World) -> World:
    """1.3 (ana) and 1.5 (bea) registered; each clone has the token of its line."""
    give_token(world.ana, "1.3", TOKENS["1.3"])
    give_token(world.bea, "1.5", TOKENS["1.5"])
    on(world.ana, lambda: registry.create("1.3", pair(world)))
    (world.faults / "pushes").unlink()
    return world


Change = Callable[[Registry], Registry | None]


def with_files(line: str, *files: str, before: Callable[[], object] | None = None) -> Change:
    """A change of the files of <line>. <before> runs once, between the read and the push."""
    todo = [before] if before else []

    def change(found: Registry) -> Registry:
        if todo:
            todo.pop()()
        mine = found.line(line)
        assert mine
        return found.with_line(replace(mine, files=files))

    return change


def updating(
    line: str, change: Change, step: str = "files", seen: str = ""
) -> Callable[[], registry.Snapshot | None]:
    return lambda: registry.update(line, step, change, seen=seen)


def write_files(clone: Path, line: str, *files: str, **options: Any) -> registry.Snapshot | None:
    return on(clone, updating(line, with_files(line, *files, **options)))


def refused(clone: Path, action: Callable[[], object], match: str) -> str:
    with pytest.raises(RegistryError, match=match) as caught:
        on(clone, action)
    text = str(caught.value)
    assert re.fullmatch(r"parallel: .+ → .+", text), text  # one line: "." has no newline
    return text


def release(found: Registry) -> None:
    """The change that deletes the registry."""


# ── message ──────────────────────────────────────────────────────────────────


def test_the_message_is_the_designed_one(world: World) -> None:
    give_token(world.ana, "1.3", TOKENS["1.3"])
    on(world.ana, lambda: registry.create("1.3", pair(world)))
    body = world.body()
    at = body.pop("at")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", at)
    empty: dict[str, Any] = {"context": [], "depends": [], "state": "active", "interrupt": None}
    assert body == {
        "v": 2,
        "phase": "01",
        "base": world.base(),
        "lines": [
            {
                "kind": "task",
                "id": line,
                "branch": f"feat/{line}-x",
                "owner": owner,
                "host": HOSTS[line],
                "token": TOKENS[line],
                "files": [name],
                **empty,
            }
            for line, owner, name in (("1.3", "ana", "a0"), ("1.5", "bea", "b0"))
        ],
        "pr": None,
    }


def test_the_tag_tells_no_personal_data(paired: World) -> None:
    raw = paired.git(paired.origin, "cat-file", "tag", paired.oid)
    assert EMAIL not in raw and "Some One" not in raw
    assert f"object {paired.base()}" in raw


def test_paths_survive_whatever_their_bytes(paired: World) -> None:
    names = ("sp ace\n.py", "\udcff.py", "ñ.py")
    write_files(paired.ana, "1.3", *names)
    found = on(paired.bea, registry.read)
    assert found and set(found.registry.lines[0].files) == set(names)


def mutations() -> dict[str, Callable[[dict[str, Any]], object]]:
    def line(**changes: Any) -> Callable[[dict[str, Any]], object]:
        return lambda body: body["lines"][0].update(changes)

    pr = {"id": "1.3", "token": TOKENS["1.3"], "branch": "b", "head": "a" * 40, "state": "open"}
    return {
        "version 1": lambda body: body.update(v=1),
        "version 3": lambda body: body.update(v=3),
        "no version": lambda body: body.pop("v"),
        "unknown field": lambda body: body.update(extra=1),
        "missing field": lambda body: body.pop("pr"),
        "one line": lambda body: body["lines"].pop(),
        "three lines": lambda body: body["lines"].append(
            {**body["lines"][0], "id": "1.6", "token": TOKENS["new"]}
        ),
        "no list of lines": lambda body: body.update(lines={}),
        "same id twice": lambda body: body["lines"][1].update(id="1.3"),
        "same branch twice": line(branch="feat/1.5-x"),
        "same token twice": line(token=TOKENS["1.5"]),
        "bad id": line(id="../1.3"),
        "kind of another id": line(kind="issue"),
        "an email as owner": line(owner=EMAIL),
        "no host while active": line(host=None),
        "a host while reserved": line(state="reserved"),
        "a raw host name": line(host="my-laptop"),
        "unknown state": line(state="done"),
        "a path that is no text": line(files=[1]),
        "files as text": line(files="src"),
        "a token that is no uuid": line(token="x"),
        "a branch that is an option": line(branch="--force"),
        "an interrupt nobody defined": line(interrupt={"id": "ISS-1"}),
        "base that is no commit": lambda body: body.update(base="main"),
        "a date that is no date": lambda body: body.update(at="today"),
        "pr of no line": lambda body: body.update(pr={**pr, "id": "1.9"}),
        "pr in an unknown state": lambda body: body.update(pr={**pr, "state": "merged"}),
    }


@pytest.mark.parametrize("name", mutations())
def test_an_unreadable_registry_is_an_error_never_free(paired: World, name: str) -> None:
    body = paired.body()
    mutations()[name](body)
    oid = paired.put(json.dumps(body))
    everything_refuses(paired, oid)


@pytest.mark.parametrize("message", ["not json", "[]", "2", '{"v": 2}', "null", "[" * 100_000])
def test_a_message_that_is_no_registry_is_an_error(paired: World, message: str) -> None:
    everything_refuses(paired, paired.put(message))


def test_a_repeated_field_is_an_error(paired: World) -> None:
    text = json.dumps(paired.body()).replace('"files": ["a0"]', '"files": ["z"], "files": ["a0"]')
    everything_refuses(paired, paired.put(text))


def test_a_tag_of_another_commit_than_its_base_is_an_error(paired: World) -> None:
    """An update would take that base, maybe a private commit of this clone, to origin."""
    paired.git(paired.ana, "commit", "-q", "--allow-empty", "-m", "private")
    private = paired.git(paired.ana, "rev-parse", "HEAD")
    everything_refuses(paired, paired.put(json.dumps({**paired.body(), "base": private})))


def test_a_replaced_object_is_not_what_origin_has(paired: World) -> None:
    old = paired.oid
    write_files(paired.bea, "1.5", "b1")
    on(paired.ana, registry.read)
    paired.git(paired.ana, "replace", paired.oid, old)
    write_files(paired.ana, "1.3", "a1")
    paired.holds(("a1",), ("b1",))


def test_a_message_with_undecodable_bytes_is_an_error(paired: World) -> None:
    """git gives bytes: read as text, a path could silently become another one."""
    raw = json.dumps(paired.body()).replace('"a0"', '"a\udcff"').encode("utf-8", "surrogateescape")
    note = paired.faults / "message"
    note.write_bytes(raw)
    where = ("-c", "i18n.commitEncoding=latin-1")
    paired.git(paired.bea, *where, "tag", "-a", "harness/parallel", "-F", str(note), "origin/main")
    paired.git(paired.bea, "push", "-q", "-f", "origin", f"{TAG}:{REF}")
    everything_refuses(paired, paired.oid)


def test_a_lightweight_tag_is_an_error(paired: World) -> None:
    paired.git(paired.origin, "update-ref", REF, paired.base())
    everything_refuses(paired, paired.base())


def everything_refuses(world: World, oid: str) -> None:
    called: list[Registry] = []
    actions: tuple[Callable[[], object], ...] = (
        registry.read,
        lambda: registry.create("1.3", pair(world)),
        lambda: registry.update("1.3", "files", lambda found: called.append(found)),
    )
    for action in actions:
        refused(world.ana, action, "registry in origin")
    assert world.oid == oid and not called
    assert world.pushes() <= 1  # only the one `put` made


def test_an_unknown_version_says_to_update_the_harness(paired: World) -> None:
    paired.put(json.dumps({**paired.body(), "v": 3}))
    assert "update the harness" in refused(paired.ana, registry.read, "version 3")


def test_a_registry_with_an_open_pr_and_a_reserved_line_is_valid(world: World) -> None:
    give_token(world.ana, "1.3", TOKENS["1.3"])
    slot = PullRequest("1.3", TOKENS["1.3"], "feat/1.3-x", "a" * 40, "pending")
    lines = (entry("1.3", "ana"), entry("1.5", "bea", state="reserved", host=None))
    wanted = pair(world, lines=lines, pr=slot)
    on(world.ana, lambda: registry.create("1.3", wanted))
    found = on(world.bea, registry.read)
    assert found and found.registry.lines == lines and found.registry.pr == slot


def test_an_invalid_registry_is_never_published(world: World) -> None:
    give_token(world.ana, "1.3", TOKENS["1.3"])
    bad = pair(world, lines=(entry("1.3", EMAIL), entry("1.5", "bea")))
    refused(world.ana, lambda: registry.create("1.3", bad), "owner")
    assert world.pushes() == 0
    world.holds()


def test_the_host_is_a_hash_of_the_machine_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = "0123456789abcdef0123456789abcdef"
    (tmp_path / "id").write_text(f"{raw}\n")
    monkeypatch.setattr(registry, "MACHINE_ID_FILES", (tmp_path / "none", tmp_path / "id"))
    assert registry.host_id() == hashlib.sha256(raw.encode()).hexdigest()[:12]


@pytest.mark.parametrize("text", [None, "", "uninitialized\n"])
def test_a_machine_without_id_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str | None
) -> None:
    if text is not None:
        (tmp_path / "id").write_text(text)
    monkeypatch.setattr(registry, "MACHINE_ID_FILES", (tmp_path / "id",))
    refused(tmp_path, registry.host_id, "machine-id")


# ── read: absent, stale cache, unreachable ───────────────────────────────────


def test_an_absent_tag_is_no_registry_whatever_the_clone_remembers(paired: World) -> None:
    paired.holds(("a0",), ("b0",))  # both clones have it cached
    paired.git(paired.ana, "tag", "harness/parallel", "origin/main")
    paired.git(paired.origin, "update-ref", "-d", REF)
    assert on(paired.ana, registry.read) is None
    paired.git(paired.ana, "tag", "-d", "harness/parallel")
    paired.holds()


def test_a_stale_cache_is_read_again(paired: World) -> None:
    paired.holds(("a0",), ("b0",))
    stale = paired.git(paired.ana, "rev-parse", CACHE)
    write_files(paired.bea, "1.5", "b1")
    assert paired.git(paired.ana, "rev-parse", CACHE) == stale != paired.oid
    paired.holds(("a0",), ("b1",))


def test_an_unreachable_origin_refuses_whatever_the_clone_remembers(paired: World) -> None:
    paired.holds(("a0",), ("b0",))
    wanted = pair(paired)
    moved = paired.origin.rename(paired.origin.with_name("away"))
    actions: tuple[Callable[[], object], ...] = (
        registry.read,
        lambda: registry.create("1.3", wanted),
        updating("1.3", with_files("1.3", "a1")),
        updating("1.3", release, "release"),
        lambda: registry.begin("1.3"),
    )
    for action in actions:
        refused(paired.ana, action, "cannot reach origin")
    assert paired.pushes() == 0
    moved.rename(paired.origin)
    paired.holds(("a0",), ("b0",))


def test_a_registry_that_moves_while_it_is_read_is_read_again(
    paired: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_files(paired.ana, "1.3", "a1")  # bea does not have this object
    real = registry._remote_oid
    listed: list[str] = []

    def list_then_move() -> str:
        listed.append(real())
        monkeypatch.setattr(registry, "_remote_oid", real)
        write_files(paired.ana, "1.3", "a2")
        return listed[0]

    monkeypatch.setattr(registry, "_remote_oid", list_then_move)
    found = on(paired.bea, registry.read)
    assert found and found.oid == paired.oid != listed[0]
    paired.holds(("a2",), ("b0",))


def test_a_fetch_that_fails_is_no_read_even_with_the_object_here(
    paired: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    failed = subprocess.CompletedProcess([], 128, "", "fatal: hung up")
    monkeypatch.setattr(registry, "_fetch", lambda: failed)
    refused(paired.ana, registry.read, "hung up")


def test_the_tags_and_fetch_head_of_the_clone_stay_out_of_it(paired: World) -> None:
    paired.git(paired.bea, "tag", "-a", "v1", "-m", "v1")
    paired.git(paired.bea, "config", "push.followTags", "true")
    write_files(paired.bea, "1.5", "b1")
    paired.git(paired.bea, "tag", "-d", "v1")
    paired.holds(("a0",), ("b1",))
    assert not (paired.bea / ".git/FETCH_HEAD").exists()


# ── create ───────────────────────────────────────────────────────────────────


def start(world: World, clone: Path, line: str) -> registry.Snapshot:
    """What a launcher does: take a token, then register the pair with it."""

    def run() -> registry.Snapshot:
        token = registry.begin(line)
        wanted = pair(world)
        mine = wanted.line(line)
        assert mine
        return registry.create(line, wanted.with_line(replace(mine, token=token)))

    return on(clone, run)


def test_create_registers_and_keeps_the_token(world: World) -> None:
    made = start(world, world.ana, "1.3")
    assert made.oid == world.oid
    assert intent(world.ana, "1.3") == settled(made.registry.lines[0].token)
    world.holds(("a0",), ("b0",))


def test_a_second_pair_is_refused_and_names_the_first(paired: World) -> None:
    before = paired.oid
    intent_file(paired.bea, "1.5").unlink()
    text = refused(paired.bea, lambda: start(paired, paired.bea, "1.5"), "already registered")
    assert "1.3 ana" in text and "1.5 bea" in text
    assert paired.oid == before and paired.pushes() == 0


def test_another_pair_of_the_same_line_is_refused(paired: World) -> None:
    paired.git(paired.bea, "commit", "-q", "--allow-empty", "-m", "newer")
    old = paired.base()
    paired.git(paired.bea, "push", "-q", "origin", "main")
    assert paired.base() != old
    for wanted in (
        pair(paired, base=old, lines=(entry("1.3", "ana"), entry("1.6", "eve"))),
        pair(paired),  # the same lines from another base
        pair(paired, base=old, phase="02"),
    ):
        action = partial(registry.create, "1.3", wanted)
        refused(paired.ana, action, "already registered")
    paired.holds(("a0",), ("b0",))


@pytest.mark.parametrize("lose", [False, True])
def test_create_again_is_the_same_registry(world: World, lose: bool) -> None:
    if lose:
        world.fault("lost")
    first = start(world, world.ana, "1.3")
    assert world.pushes() == 1 and first.oid == world.oid
    assert start(world, world.ana, "1.3") == first
    assert world.pushes() == 1
    world.holds(("a0",), ("b0",))


def test_create_needs_the_saved_token(world: World) -> None:
    refused(world.ana, lambda: registry.create("1.3", pair(world)), "token")
    assert world.pushes() == 0
    world.holds()


@pytest.mark.parametrize("extra", [False, True])
def test_a_push_to_another_repository_is_refused(paired: World, extra: bool) -> None:
    other = paired.origin.with_name("fork.git")
    shutil.copytree(paired.origin, other)
    if extra:
        paired.git(paired.ana, "remote", "set-url", "--add", "--push", "origin", str(paired.origin))
    paired.git(paired.ana, "remote", "set-url", "--add", "--push", "origin", str(other))
    refused(paired.ana, updating("1.3", with_files("1.3", "a1")), "push")
    assert paired.pushes() == 0
    paired.holds(("a0",), ("b0",))


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        ("https://github.com/acme/app.git", "git@github.com:acme/app.git", True),
        ("https://github.com/acme/app", "ssh://git@github.com:22/Acme/app.git/", True),
        ("https://me:secret@github.com/acme/app", "https://github.com/acme/app", True),
        ("https://github.com/acme/app", "git@github.com:me/app.git", False),
        ("https://github.com/acme/app", "https://gitlab.com/acme/app", False),
        ("https://github.com/acme/app", "ssh://git@ssh.github.com:443/acme/app.git", True),
        ("https://me:secret@git.acme.com/app.git", "https://git.acme.com/app.git", True),
        ("/srv/app.git", "/srv/other.git", False),
        ("github.com/acme/app", "https://github.com/acme/app.git", False),  # a local path
        ("git@github.com/acme/app", "https://github.com/acme/app.git", False),  # no colon: too
        ("ssh://git@github.com/acme/app", "git@github.com:acme/app", True),
        # on any other server these may be two repositories
        ("ssh://git@host/srv/app.git", "git@host:srv/app.git", False),
        ("git@host:app.git", "git@host:App.git", False),
        ("https://host/app", "https://host/app.git", False),
        ("ana@host:app.git", "bea@host:app.git", False),
    ],
)
def test_two_addresses_of_one_repository(one: str, other: str, same: bool) -> None:
    assert (registry._address(one) == registry._address(other)) is same


def test_create_publishes_no_commit_of_its_own(world: World) -> None:
    """The tag carries its base to origin: an unpushed commit would go with it."""
    world.git(world.ana, "commit", "-q", "--allow-empty", "-m", "private")
    private = world.git(world.ana, "rev-parse", "HEAD")
    give_token(world.ana, "1.3", TOKENS["1.3"])
    mine = pair(world, base=private)
    refused(world.ana, lambda: registry.create("1.3", mine), "origin/main")
    world.holds()


def race_in_flight(world: World, clone: Path, rival: str) -> None:
    """<rival> (python) runs once after git compared the lease with what origin announced
    and before origin takes the push: only origin itself can arbitrate. (Inside a hook the
    first `git` is the real one, so the pushes of <rival> are not counted.)"""
    hook = clone / ".git/hooks/pre-push"
    hook.parent.mkdir(exist_ok=True)
    code = f"import sys; sys.path[:0] = {sys.path!r}; import test_parallel_registry as t; {rival}"
    hook.write_text(
        f"#!{sys.executable}\nimport os, subprocess, sys\nos.remove(__file__)\n"
        "env = {k: v for k, v in os.environ.items() if k not in ('GIT_DIR', 'GIT_PREFIX')}\n"
        f"sys.exit(subprocess.run([sys.executable, '-c', {code!r}], env=env).returncode)\n"
    )
    hook.chmod(0o755)


def world_code(world: World) -> str:
    paths = ", ".join(
        f"t.Path({str(p)!r})" for p in (world.origin, world.ana, world.bea, world.faults)
    )
    return f"t.World({paths})"


def test_the_base_is_checked_against_the_main_that_origin_has(world: World) -> None:
    """The local origin/main may remember commits that origin dropped."""
    world.git(world.ana, "commit", "-q", "--allow-empty", "-m", "dropped")
    dropped = world.git(world.ana, "rev-parse", "HEAD")
    world.git(world.ana, "update-ref", "refs/remotes/origin/main", dropped)
    give_token(world.ana, "1.3", TOKENS["1.3"])
    mine = pair(world, base=dropped)
    refused(world.ana, lambda: registry.create("1.3", mine), "origin/main")
    world.holds()


def test_two_pairs_registered_at_once_leave_one(world: World) -> None:
    race_in_flight(world, world.ana, f"w = {world_code(world)}; t.start(w, w.bea, '1.5')")
    refused(world.ana, lambda: start(world, world.ana, "1.3"), "already registered")
    assert world.pushes() == 1
    token = world.body()["lines"][1]["token"]
    assert token == intent(world.bea, "1.5")["token"]
    world.holds(("a0",), ("b0",))


# ── update ───────────────────────────────────────────────────────────────────


def test_update_changes_one_line(paired: World) -> None:
    made = write_files(paired.ana, "1.3", "a2", "a1")
    assert made and made.oid == paired.oid
    paired.holds(("a1", "a2"), ("b0",))


def test_an_update_that_changes_nothing_writes_nothing(paired: World) -> None:
    before = paired.oid
    write_files(paired.ana, "1.3", "a0")
    assert paired.oid == before and paired.pushes() == 0


def test_the_loser_of_a_race_reads_again_and_recomputes(paired: World) -> None:
    seen: list[tuple[str, ...]] = []

    def change(found: Registry) -> Registry:
        seen.append(found.lines[1].files)
        if len(seen) == 1:
            write_files(paired.bea, "1.5", "b1")
        made = with_files("1.3", f"a-after-{found.lines[1].files[0]}")(found)
        assert made
        return made

    on(paired.ana, lambda: registry.update("1.3", "files", change))
    assert seen == [("b0",), ("b1",)]
    assert paired.pushes() == 3  # ana (rejected), bea, ana again
    paired.holds(("a-after-b1",), ("b1",))


def test_origin_arbitrates_a_race_that_git_did_not_see(paired: World) -> None:
    race_in_flight(
        paired, paired.ana, f"w = {world_code(paired)}; t.write_files(w.bea, '1.5', 'b1')"
    )
    write_files(paired.ana, "1.3", "a1")
    assert paired.pushes() == 2  # the first one was refused by origin
    paired.holds(("a1",), ("b1",))


def test_two_processes_at_once_lose_nothing(paired: World, tmp_path: Path) -> None:
    """Both read the same registry before either writes."""
    code = (
        "import sys; sys.path[:0] = {path!r}; import test_parallel_registry as t; "
        "t.write_files(t.Path('.'), {line!r}, {name!r}, before=lambda: t.meet({meet!r}, {line!r}))"
    )
    runs = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                code.format(path=sys.path, line=line, name=name, meet=str(tmp_path)),
            ],
            cwd=clone,
            stderr=subprocess.PIPE,
            text=True,
        )
        for clone, line, name in ((paired.ana, "1.3", "a1"), (paired.bea, "1.5", "b1"))
    ]
    for run in runs:
        _, err = run.communicate(timeout=60)
        assert run.returncode == 0, err
    assert paired.pushes() == 3
    paired.holds(("a1",), ("b1",))


def meet(where: str, name: str) -> None:
    """Wait until both lines have got here."""
    (Path(where) / f"ready-{name}").touch()
    limit = time.monotonic() + 30
    while len(list(Path(where).glob("ready-*"))) < 2:
        assert time.monotonic() < limit, "the other process never arrived"
        time.sleep(0.01)


def test_three_lost_races_are_a_failure(paired: World) -> None:
    rounds = iter(range(1, 9))

    def change(found: Registry) -> Registry | None:
        write_files(paired.bea, "1.5", f"b{next(rounds)}")
        return with_files("1.3", "a1")(found)

    refused(paired.ana, lambda: registry.update("1.3", "files", change), "3 attempts")
    last = next(rounds) - 1
    assert paired.pushes() == last + 3  # bea's, and 3 of ana
    paired.holds(("a0",), (f"b{last}",))
    write_files(paired.ana, "1.3", "a1")  # the retry works
    paired.holds(("a1",), (f"b{last}",))


def test_a_failed_push_is_tried_again(paired: World) -> None:
    paired.fault("fail-once")
    write_files(paired.ana, "1.3", "a1")
    assert paired.pushes() == 2
    paired.holds(("a1",), ("b0",))


def test_a_push_that_always_fails_says_why_and_keeps_the_intent(paired: World) -> None:
    paired.fault("fail")
    lease = paired.oid
    text = refused(
        paired.ana, lambda: registry.update("1.3", "files", with_files("1.3", "a1")), "3 attempts"
    )
    assert "unable to access origin" in text
    assert paired.pushes() == 3
    saved = intent(paired.ana, "1.3")
    assert saved["token"] == TOKENS["1.3"]
    assert saved["pending"]["step"] == "files" and saved["pending"]["lease"] == lease
    (paired.faults / "mode").unlink()
    paired.holds(("a0",), ("b0",))


def test_a_lost_answer_is_an_applied_update(paired: World) -> None:
    paired.fault("lost")
    made = write_files(paired.ana, "1.3", "a1")
    assert made and made.oid == paired.oid
    assert paired.pushes() == 1
    assert intent(paired.ana, "1.3")["pending"] is None
    paired.holds(("a1",), ("b0",))


def test_a_lost_answer_on_the_last_attempt_is_applied_too(
    paired: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(registry, "ATTEMPTS", 1)
    paired.fault("lost")
    write_files(paired.ana, "1.3", "a1")
    assert paired.pushes() == 1
    paired.holds(("a1",), ("b0",))


def test_a_lost_answer_with_another_update_on_top_is_applied(
    paired: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = registry._push

    def push(lease: str, target: str) -> Any:
        res = real(lease, target)
        monkeypatch.setattr(registry, "_push", real)
        write_files(paired.bea, "1.5", "b1")
        return subprocess.CompletedProcess(res.args, 128, "", "fatal: hung up")

    monkeypatch.setattr(registry, "_push", push)
    write_files(paired.ana, "1.3", "a1")
    assert paired.pushes() == 2
    paired.holds(("a1",), ("b1",))


def activate(found: Registry) -> Registry:
    """A transition that refuses when it is already made."""
    if found.lines[0].state != "provisional":
        raise RegistryError("1.3 is not provisional", "look at it")
    return found.with_line(replace(found.lines[0], state="active"))


@pytest.mark.parametrize("on_top", [False, True])
def test_a_transition_that_landed_is_not_refused(
    paired: World, monkeypatch: pytest.MonkeyPatch, on_top: bool
) -> None:
    def provisional(found: Registry) -> Registry:
        return found.with_line(replace(found.lines[0], state="provisional"))

    on(paired.ana, updating("1.3", provisional, "enlist"))
    real = registry._push

    def push(lease: str, target: str) -> Any:
        res = real(lease, target)
        monkeypatch.setattr(registry, "_push", real)
        if on_top:
            write_files(paired.bea, "1.5", "b1")
        return subprocess.CompletedProcess(res.args, 128, "", "fatal: hung up")

    monkeypatch.setattr(registry, "_push", push)
    action = updating("1.3", activate, "activate")
    made = on(paired.ana, action)
    assert made and made.registry.lines[0].state == "active"
    assert intent(paired.ana, "1.3")["pending"] is None
    refused(paired.ana, action, "not provisional")  # it is settled: this is a new attempt
    paired.holds(("a0",), ("b1",) if on_top else ("b0",))


def test_a_step_that_landed_before_a_crash_does_not_answer_for_a_new_change(
    paired: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same step, other files: they clash, and a1 being in origin is no yes to them."""
    with monkeypatch.context() as patch, pytest.raises(Crash):
        crash_after(patch, "_push")
        write_files(paired.ana, "1.3", "a1")

    def clash(found: Registry) -> Registry:
        raise RegistryError("a2 is in 1.5 too", "re-plan one")

    refused(paired.ana, updating("1.3", clash), "a2 is in 1.5")
    paired.holds(("a1",), ("b0",))


def test_a_crashed_release_does_not_answer_for_the_next_pair(
    paired: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The line is in a new pair now, and it is that one that is being released."""
    with monkeypatch.context() as patch, pytest.raises(Crash):
        crash_after(patch, "_push")
        on(paired.ana, updating("1.3", release, "release"))
    other = "44444444-4444-4444-8444-444444444444"
    lines = (entry("1.3", "eve", token=TOKENS["new"]), entry("1.6", "bea", token=other))
    give_token(paired.bea, "1.3", TOKENS["new"])
    on(paired.bea, lambda: registry.create("1.3", pair(paired, lines=lines)))
    on(paired.ana, updating("1.3", release, "release", seen=TOKENS["new"]))
    paired.holds()


def test_origin_lost_after_the_push_keeps_the_intent(
    paired: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The push landed, but nobody can tell: it is said, and the retry finds it."""
    real, away = registry._push, paired.origin.with_name("away")

    def push(lease: str, target: str) -> Any:
        res = real(lease, target)
        paired.origin.rename(away)
        return subprocess.CompletedProcess(res.args, 128, "", "fatal: hung up")

    monkeypatch.setattr(registry, "_push", push)
    action = updating("1.3", with_files("1.3", "a1"))
    refused(paired.ana, action, "cannot reach origin")
    assert intent(paired.ana, "1.3")["pending"]["step"] == "files"
    monkeypatch.setattr(registry, "_push", real)
    away.rename(paired.origin)
    on(paired.ana, action)
    assert paired.pushes() == 1
    assert intent(paired.ana, "1.3")["pending"] is None
    paired.holds(("a1",), ("b0",))


@pytest.mark.parametrize("token", ["", TOKENS["new"]])
def test_a_line_of_another_clone_is_not_changed(paired: World, token: str) -> None:
    if token:
        give_token(paired.ana, "1.5", token)
    action = updating("1.5", with_files("1.5", "x"))
    assert "1.5" in refused(paired.ana, action, "token")
    assert paired.pushes() == 0
    paired.holds(("a0",), ("b0",))


def test_a_change_of_the_other_entry_is_refused(paired: World) -> None:
    changes: tuple[Change, ...] = (
        with_files("1.5", "x"),
        lambda found: replace(found, lines=(found.lines[0], entry("1.6", "eve"))),
        lambda found: replace(found, lines=found.lines[::-1]),
        lambda found: replace(found, phase="02"),
        lambda found: replace(found, base="a" * 40),
    )
    for change in changes:
        refused(paired.ana, updating("1.3", change), "only")
    assert paired.pushes() == 0
    paired.holds(("a0",), ("b0",))


def test_a_line_outside_the_pair_is_refused(paired: World) -> None:
    action = updating("1.9", with_files("1.9", "x"))
    assert "1.3 ana" in refused(paired.ana, action, "1.9 is not in the pair")


@pytest.mark.parametrize("line", ["", "../x", "1.3\n", "ISS-"])
def test_a_bad_line_name_is_refused(paired: World, line: str) -> None:
    refused(paired.ana, lambda: registry.begin(line), "not a line")


def test_update_without_a_registry_is_refused(world: World) -> None:
    action = updating("1.3", with_files("1.3", "x"))
    refused(world.ana, action, "no pair")
    world.holds()


# ── the token: join, abandon ─────────────────────────────────────────────────


def take_over(clone: Path, line: str, seen: str) -> str:
    """What a join does: rotate the token of the entry that was seen."""

    def run() -> str:
        token = registry.begin(line)

        def change(found: Registry) -> Registry:
            mine = found.line(line)
            assert mine
            return found.with_line(replace(mine, token=token))

        registry.update(line, "join", change, seen=seen)
        return token

    return on(clone, run)


@pytest.mark.parametrize("fault", ["", "lost", "fail-once"])
def test_a_line_is_taken_over_with_the_token_that_was_seen(paired: World, fault: str) -> None:
    intent_file(paired.bea, "1.5").unlink()
    if fault:
        paired.fault(fault)
    token = take_over(paired.bea, "1.5", TOKENS["1.5"])
    assert paired.body()["lines"][1]["token"] == token != TOKENS["1.5"]
    assert intent(paired.bea, "1.5") == settled(token, "active")
    paired.holds(("a0",), ("b0",))
    stale = updating("1.5", with_files("1.5"), "abandon", seen=TOKENS["1.5"])
    refused(paired.ana, stale, "token")  # an old abandon does not match any more
    refused(paired.bea, stale, "token")  # not even where the new token is


def test_a_join_goes_on_after_a_crash(paired: World, monkeypatch: pytest.MonkeyPatch) -> None:
    intent_file(paired.bea, "1.5").unlink()
    with monkeypatch.context() as patch, pytest.raises(Crash):
        crash_after(patch, "_push")
        take_over(paired.bea, "1.5", TOKENS["1.5"])
    token = take_over(paired.bea, "1.5", TOKENS["1.5"])
    assert paired.pushes() == 1
    assert paired.body()["lines"][1]["token"] == token
    assert intent(paired.bea, "1.5") == settled(token, "active")


def test_a_pending_step_does_not_open_the_door_to_an_old_token(paired: World) -> None:
    """A release with the token of now failed; another one with the old token comes."""
    take_over(paired.bea, "1.5", TOKENS["1.5"])
    old = TOKENS["new"]
    paired.fault("fail")
    refused(paired.bea, updating("1.5", release, "release"), "3 attempts")
    (paired.faults / "mode").unlink()
    refused(paired.bea, updating("1.5", release, "release", seen=old), "token")
    paired.holds(("a0",), ("b0",))


def test_a_token_is_not_used_again_after_its_delete(
    paired: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The delete landed, nobody settled it, and the line starts again."""
    with monkeypatch.context() as patch, pytest.raises(Crash):
        crash_after(patch, "_push")
        on(paired.ana, updating("1.3", release, "release"))
    made = start(paired, paired.ana, "1.3")
    assert made.registry.lines[0].token != TOKENS["1.3"]
    refused(paired.bea, updating("1.3", release, "release", seen=TOKENS["1.3"]), "token")
    paired.holds(("a0",), ("b0",))


def test_the_token_of_a_create_that_came_and_went_is_not_used_again(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The create landed and crashed, and somebody released that pair."""
    with monkeypatch.context() as patch, pytest.raises(Crash):
        crash_after(patch, "_push")
        start(world, world.ana, "1.3")
    old = world.body()["lines"][0]["token"]
    on(world.bea, updating("1.3", release, "release", seen=old))
    start(world, world.ana, "1.3")
    refused(world.bea, updating("1.3", release, "release", seen=old), "token")
    world.holds(("a0",), ("b0",))


@pytest.mark.parametrize("crash", [False, True])
def test_a_pair_released_between_begin_and_create_is_over(
    world: World, monkeypatch: pytest.MonkeyPatch, crash: bool
) -> None:
    """begin found the pair, so its token is known: it must not name a new one."""
    if crash:
        with monkeypatch.context() as patch, pytest.raises(Crash):
            crash_after(patch, "_push")
            start(world, world.ana, "1.3")
    else:
        start(world, world.ana, "1.3")
    token = on(world.ana, lambda: registry.begin("1.3"))
    on(world.bea, updating("1.3", release, "release", seen=token))
    wanted = pair(world)
    again = wanted.with_line(replace(wanted.lines[0], token=token))
    refused(world.ana, lambda: registry.create("1.3", again), "is over")
    world.holds()
    start(world, world.ana, "1.3")  # a new begin gives another token
    assert world.body()["lines"][0]["token"] != token


def test_a_delete_that_lost_is_not_done_because_the_tokens_changed(paired: World) -> None:
    """Both lines were taken over meanwhile: other tokens, the same pair."""
    paired.fault("fail")
    refused(paired.ana, updating("1.3", release, "release"), "3 attempts")
    (paired.faults / "mode").unlink()
    with contextlib.chdir(paired.bea):
        for line in ("1.3", "1.5"):
            intent_file(paired.bea, line).unlink(missing_ok=True)
            take_over(paired.bea, line, TOKENS[line])
    refused(paired.ana, updating("1.3", release, "release"), "token")
    paired.holds(("a0",), ("b0",))


def test_a_token_that_was_not_saved_is_not_published(paired: World) -> None:
    def rotate(found: Registry) -> Registry:
        return found.with_line(replace(found.lines[0], token=TOKENS["new"]))

    refused(paired.ana, updating("1.3", rotate), "token")
    assert paired.pushes() == 0
    paired.holds(("a0",), ("b0",))


def test_one_operation_at_a_time_on_a_line(paired: World) -> None:
    """Two processes in one worktree: the second cannot change the token of the first."""

    def change(found: Registry) -> Registry | None:
        refused(paired.ana, lambda: registry.begin("1.3"), "another operation")
        refused(paired.ana, updating("1.3", with_files("1.3", "x")), "another operation")
        return with_files("1.3", "a1")(found)

    on(paired.ana, updating("1.3", change))
    assert on(paired.ana, lambda: registry.begin("1.3")) == TOKENS["1.3"]
    paired.holds(("a1",), ("b0",))


def test_a_token_replaced_by_another_begin_creates_nothing(world: World) -> None:
    first = on(world.ana, lambda: registry.begin("1.3"))
    second = on(world.ana, lambda: registry.begin("1.3"))
    wanted = pair(world)
    stale = wanted.with_line(replace(wanted.lines[0], token=first))
    assert first != second
    refused(world.ana, lambda: registry.create("1.3", stale), "saved token")
    world.holds()


def test_whoever_acts_on_a_line_of_others_keeps_no_token(paired: World) -> None:
    on(paired.ana, updating("1.5", with_files("1.5", "x"), "abandon", seen=TOKENS["1.5"]))
    assert not intent_file(paired.ana, "1.5").exists()
    paired.holds(("a0",), ("x",))


def test_begin_keeps_the_token_that_origin_has(paired: World) -> None:
    assert on(paired.ana, lambda: registry.begin("1.3")) == TOKENS["1.3"]
    paired.git(paired.origin, "update-ref", "-d", REF)  # its pair is over
    fresh = on(paired.ana, lambda: registry.begin("1.3"))
    assert fresh != TOKENS["1.3"] and intent(paired.ana, "1.3")["token"] == fresh


def test_begin_keeps_the_token_of_a_push_that_may_still_land(paired: World) -> None:
    intent_file(paired.bea, "1.5").unlink()
    paired.fault("fail")
    refused(paired.bea, lambda: take_over(paired.bea, "1.5", TOKENS["1.5"]), "3 attempts")
    (paired.faults / "mode").unlink()
    saved = intent(paired.bea, "1.5")["token"]
    assert take_over(paired.bea, "1.5", TOKENS["1.5"]) == saved
    paired.holds(("a0",), ("b0",))


def test_begin_rotates_the_token_of_an_abandoned_line(paired: World) -> None:
    def abandon(found: Registry) -> Registry:
        return found.with_line(replace(found.lines[1], state="abandoned"))

    on(paired.ana, lambda: registry.update("1.5", "abandon", abandon, seen=TOKENS["1.5"]))
    assert on(paired.bea, lambda: registry.begin("1.5")) != TOKENS["1.5"]


@pytest.mark.parametrize(
    "text", ["", "{", "[]", '{"token": 1, "pending": null, "published": true}', '{"token": ""}']
)
def test_a_broken_intent_is_an_error_never_a_new_token(paired: World, text: str) -> None:
    intent_file(paired.ana, "1.3").write_text(text)
    actions: tuple[Callable[[], object], ...] = (
        lambda: registry.begin("1.3"),
        updating("1.3", with_files("1.3", "a1")),
    )
    for action in actions:
        refused(paired.ana, action, "harness-parallel-1.3")
    assert intent_file(paired.ana, "1.3").read_text() == text
    paired.holds(("a0",), ("b0",))


def test_nothing_is_pushed_when_the_intent_cannot_be_saved(
    paired: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", broken)
    action = updating("1.3", with_files("1.3", "a1"))
    refused(paired.ana, action, "disk full")
    assert paired.pushes() == 0
    paired.holds(("a0",), ("b0",))


# ── delete ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("fault", "pushes"), [("", 1), ("lost", 1), ("fail-once", 2)])
def test_delete(paired: World, fault: str, pushes: int) -> None:
    if fault:
        paired.fault(fault)
    assert on(paired.ana, lambda: registry.update("1.3", "release", release)) is None
    assert paired.pushes() == pushes
    assert not intent_file(paired.ana, "1.3").exists()
    paired.holds()


def test_a_delete_with_an_old_lease_deletes_nothing(paired: World) -> None:
    """The registry that was judged free to delete is not the one in origin any more."""

    def change(found: Registry) -> Registry | None:
        if found.lines[1].files == ("b0",):
            write_files(paired.bea, "1.5", "b1")
            return None
        raise RegistryError("1.5 is still open", "wait for it")

    refused(paired.ana, lambda: registry.update("1.3", "release", change), "still open")
    assert paired.pushes() == 2  # ana's delete was sent and refused
    paired.holds(("a0",), ("b1",))


def test_the_lease_alone_protects_from_an_old_delete(paired: World) -> None:
    old = paired.oid
    write_files(paired.bea, "1.5", "b1")
    assert on(paired.ana, lambda: registry._push(old, "")).returncode != 0
    paired.holds(("a0",), ("b1",))


def test_a_delete_in_flight_does_not_take_a_newer_registry(paired: World) -> None:
    race_in_flight(
        paired, paired.ana, f"w = {world_code(paired)}; t.write_files(w.bea, '1.5', 'b1')"
    )

    def change(found: Registry) -> Registry | None:
        return None if found.lines[1].files == ("b0",) else found

    assert on(paired.ana, lambda: registry.update("1.3", "release", change)) is not None
    paired.holds(("a0",), ("b1",))


@pytest.mark.parametrize("crash", [False, True])
def test_a_lost_delete_does_not_take_the_next_pair(
    paired: World, monkeypatch: pytest.MonkeyPatch, crash: bool
) -> None:
    real = registry._push
    other = "44444444-4444-4444-8444-444444444444"
    lines = (entry("1.6", "eve", ("c0",)), entry("1.7", "bea", ("d0",), token=other))

    def push(lease: str, target: str) -> Any:
        res = real(lease, target)
        monkeypatch.setattr(registry, "_push", real)
        give_token(paired.bea, "1.6", TOKENS["new"])
        on(paired.bea, lambda: registry.create("1.6", pair(paired, lines=lines)))
        paired.git(paired.ana, "fetch", "-q", "--no-tags", "origin", f"+{REF}:{CACHE}")
        paired.git(paired.ana, "gc", "-q", "--prune=now")  # the deleted tag is gone for good
        if crash:
            raise Crash
        return subprocess.CompletedProcess(res.args, 128, "", "fatal: hung up")

    monkeypatch.setattr(registry, "_push", push)
    if crash:
        with pytest.raises(Crash):
            on(paired.ana, updating("1.3", release, "release"))
    assert on(paired.ana, updating("1.3", release, "release")) is None
    assert not intent_file(paired.ana, "1.3").exists()
    paired.holds(("c0",), ("d0",))


def test_no_push_of_a_clone_brings_a_released_pair_back(paired: World) -> None:
    """Under refs/tags/ an ordinary fetch copied the registry, and `git push --tags` from
    that clone registered the released pair again."""
    paired.holds(("a0",), ("b0",))
    paired.git(paired.bea, "fetch", "-q", "--tags", "origin")
    assert paired.git(paired.bea, "for-each-ref", "refs/tags") == ""
    assert paired.git(paired.bea, "for-each-ref", CACHE) != ""  # its copy has another name
    on(paired.ana, updating("1.3", release, "release"))
    paired.git(paired.bea, "fetch", "-q", "origin")
    paired.git(paired.bea, "push", "-q", "--tags", "origin")
    paired.git(paired.bea, "push", "-q", "--all", "origin")
    paired.holds()


def test_pushing_the_harness_refs_of_a_clone_does_not_write_the_registry(paired: World) -> None:
    """Each one goes to origin under its own name, and the copy of the registry is not REF."""
    paired.holds(("a0",), ("b0",))
    on(paired.ana, updating("1.3", release, "release"))
    paired.git(paired.bea, "push", "-q", "origin", "refs/harness/*:refs/harness/*")
    assert paired.oid == "" and on(paired.ana, registry.read) is None


def test_a_tag_of_that_name_in_origin_is_not_the_registry(world: World) -> None:
    world.git(world.bea, "tag", "-a", "harness/parallel", "-m", "{}", "origin/main")
    world.git(world.bea, "push", "-q", "origin", TAG)
    assert on(world.ana, registry.read) is None


def test_deleting_what_is_gone_is_refused(world: World) -> None:
    refused(world.ana, lambda: registry.update("1.3", "release", release), "no pair")


# ── crash after every local step ─────────────────────────────────────────────


STEPS = ("_make_tag", "_save", "_push", "_cache", "_settle")


def crash_after(monkeypatch: pytest.MonkeyPatch, step: str) -> None:
    real = getattr(registry, step)

    def run(*args: Any, **kwargs: Any) -> None:
        real(*args, **kwargs)
        raise Crash

    monkeypatch.setattr(registry, step, run)


@pytest.mark.parametrize("step", STEPS)
def test_create_goes_on_after_a_crash(
    world: World, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    on(world.ana, lambda: registry.begin("1.3"))
    with monkeypatch.context() as patch, pytest.raises(Crash):
        crash_after(patch, step)
        token = intent(world.ana, "1.3")["token"]
        lines = (entry("1.3", "ana", ("a0",), token=token), pair(world).lines[1])
        on(world.ana, lambda: registry.create("1.3", pair(world, lines=lines)))
    made = start(world, world.ana, "1.3")
    assert made.registry.lines[0].token == intent(world.ana, "1.3")["token"]
    assert intent(world.ana, "1.3")["pending"] is None
    assert world.pushes() == 1
    world.holds(("a0",), ("b0",))


@pytest.mark.parametrize("step", STEPS)
def test_update_goes_on_after_a_crash(
    paired: World, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    with monkeypatch.context() as patch, pytest.raises(Crash):
        crash_after(patch, step)
        write_files(paired.ana, "1.3", "a1")
    write_files(paired.ana, "1.3", "a1")
    assert paired.pushes() == 1
    assert intent(paired.ana, "1.3") == settled(TOKENS["1.3"])
    paired.holds(("a1",), ("b0",))


@pytest.mark.parametrize("step", ["_save", "_push", "_cache"])
def test_delete_goes_on_after_a_crash(
    paired: World, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    action = updating("1.3", release, "release")
    with monkeypatch.context() as patch, pytest.raises(Crash):
        crash_after(patch, step)
        on(paired.ana, action)
    assert on(paired.ana, action) is None
    assert paired.pushes() == 1
    assert not intent_file(paired.ana, "1.3").exists()
    paired.holds()


def test_a_crashed_delete_answers_only_for_itself(
    paired: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch, pytest.raises(Crash):
        crash_after(patch, "_push")
        on(paired.ana, lambda: registry.update("1.3", "release", release))
    action = updating("1.3", with_files("1.3", "a1"))
    refused(paired.ana, action, "no pair")


# ── the rest of the harness ──────────────────────────────────────────────────


def test_the_check_looks_at_the_same_ref() -> None:
    assert _parallel.REGISTRY_REF == registry.REF == REF


def test_nothing_is_connected_to_it_yet() -> None:
    files = [p for p in (TOOLKIT / "lib").iterdir() if p.is_file() and p.suffix != ".pyc"]
    named = {p.name for p in files if "_parallel_" in p.read_text()}
    names = (
        "",
        "_guard",
        "_interrupt",
        "_launch",
        "_ledger",
        "_lock",
        "_pair",
        "_publish",
        "_registry",
        "_task",
        "_update",
    )
    # Step 7c wired the kickoff claim into the task gate; step 8, the lock of task-close, the
    # PR that waits for it and the gates that a live pair closes.
    gates = {"_harness.py", "_issue.py", "_oracle.py", "_contract.py", "_pr.py", "_guard.py"}
    shell = {"review_with_codex.sh", "harness.mk"}
    # make orchestrate reads the pair and publishes a lone line's task-close.
    orchestrator = {
        f"_orchestrate{name}.py" for name in ("", "_base", "_clean", "_finish", "_plan")
    }
    status = {"plan_status.py"}  # make status shows the pair, read only
    assert (
        named <= {f"_parallel{name}.py" for name in names} | gates | orchestrator | shell | status
    )
