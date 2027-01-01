#!/usr/bin/env python3
"""Plan-gate rounds of a subtask with `migrates:` (fly-in 2.7.3).

A plan gate may rewrite an oracle of `migrates:` and still request changes. That file no
longer matches its seal until an approval re-seals it, so the next round needs what the
subtask's own oracle already has (_oracle.py replan-*): a verified copy of what is being
replaced, a check that assumes only those seals, and every difference accounted for.

  ready <leaf>      before anything runs: every declared oracle exists, is sealed and
                    matches its seal, or a rejected round rewrote it and a verified copy of
                    the sealed version exists. Keeps that copy for the rounds to come.
  drift <leaf>      exit 0 when a declared oracle differs from its seal, 1 when none does,
                    2 when it cannot be told.
  describe <leaf>   one line per declared oracle for the reviewer's prompt: its copy and
                    the names whose code differs from it now.
  digest <leaf>     one digest of the current declared oracles: the gate binds a green run
                    to the files it checked.
  accounted <leaf> <verdict>
                    exit 1 when a PLAN_APPROVED leaves a difference unnamed in its
                    `## Oracle changes` (an entry names the file and the test), when the
                    list is not the approved one or when another sealed file changed: the
                    seal would refuse it too, but only once the verdict is final.
  history <leaf>    after a re-plan's seal: append the superseded versions' diff to the
                    review history and drop the copies.
  put-back <leaf>   after a re-plan whose approval the harness refused for its list of
                    checks (_verdict.py): the sealed version of each declared oracle, and
                    what the reviewer made of it kept apart. Nothing after any other verdict.
  drop <leaf>       after a first approval: drop the copies (git has those versions).

Copies: git-path harness-replan/<leaf>/migrated/<file name>/<sha256>/<path>, guard-owned
and named after their content, so one is used only while its bytes still have the digest
asked for. With no copy of the sealed version (a round of an older toolkit kept none), the
last committed version takes its place when the migration record names it as the `old` one:
the reviewer then accounts for the whole migration, never for less.
"""

from __future__ import annotations

import difflib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _harness  # noqa: E402
import _migrate  # noqa: E402
import _oracle  # noqa: E402
from _status import say  # noqa: E402

ROOT = _oracle.ROOT
STORE = "migrated"


@dataclass(frozen=True)
class Copy:
    """A verified copy of the version a declared oracle replaces. `committed`: the last
    committed version, as no copy of the sealed one exists."""

    path: Path
    committed: bool = False


# ── the copies ───────────────────────────────────────────────────────────────


def _store(leaf: str) -> Path:
    return _oracle._git_path(_oracle.REPLAN_DIR) / leaf / STORE


def _folder(leaf: str, rel: str, digest: str) -> Path:
    return _store(leaf) / PurePosixPath(rel).name / digest


def _linked(leaf: str, folder: Path) -> bool:
    store = _store(leaf)
    chain = (store.parent.parent, store.parent, store, folder.parent, folder)
    return any(p.is_symlink() for p in chain)


def _stored(leaf: str, digest: str, rel: str) -> Path | None:
    """The copy of `rel` with exactly this digest, or None (never one that differs)."""
    folder = _folder(leaf, rel, digest)
    if _linked(leaf, folder) or not _oracle._guard_owned(folder):
        return None
    path = _oracle._regular(folder, rel)
    return path if path is not None and _oracle._sha_file(path) == digest else None


def _save(leaf: str, rel: str, data: bytes) -> None:
    """Write the copy into a folder of its own, made new (no link inside it is followed)."""
    folder = _folder(leaf, rel, _oracle._sha_bytes(data))
    if _linked(leaf, folder) or not _oracle._guard_owned(folder):
        return
    shutil.rmtree(folder, ignore_errors=True)
    _migrate._write_bytes(folder / rel, data)


def _head_bytes(rel: str) -> bytes | None:
    res = subprocess.run(
        ["git", "cat-file", "blob", f"HEAD:./{rel}"], cwd=ROOT, capture_output=True, check=False
    )
    return res.stdout if res.returncode == 0 else None


def _sealed_digest(rel: str) -> str | None:
    """The digest every owner manifest holds for `rel`; None when none does or they differ."""
    manifests = _migrate._manifests(ROOT)
    digests = {manifests[m][rel] for m in _migrate._owners(manifests, rel)}
    return digests.pop() if len(digests) == 1 else None


def _kept(leaf: str, rel: str) -> Copy | None:
    """The copy `ready` kept: of the sealed `rel`, else of the version the migration record
    replaced."""
    sealed = _sealed_digest(rel)
    if sealed is None:
        return None
    path = _stored(leaf, sealed, rel)
    if path is not None:
        return Copy(path)
    olds = sorted(_migrate.replaced(ROOT, leaf, rel, sealed))
    path = next((p for old in olds if (p := _stored(leaf, old, rel))), None)
    return None if path is None else Copy(path, committed=True)


def _take(leaf: str, rel: str, rejected: bool) -> Copy | None:
    """Keep a copy of `rel`: the working file while it matches its seal; after a rejected
    round that left none, the version in HEAD when it is the sealed one or the one the
    migration record replaced. Only `ready` takes copies: they explain a later drift."""
    sealed = _sealed_digest(rel)
    if sealed is None:
        return None
    current = _oracle._regular(ROOT, rel)
    if current is not None and _oracle._sha_file(current) == sealed:
        _save(leaf, rel, current.read_bytes())
    found = _kept(leaf, rel)
    head = _head_bytes(rel) if found is None and rejected else None
    if head is None:
        return found
    if _oracle._sha_bytes(head) in {sealed, *_migrate.replaced(ROOT, leaf, rel, sealed)}:
        _save(leaf, rel, head)
    return _kept(leaf, rel)


def _declared(leaf: str) -> list[str]:
    return sorted(_migrate._declared(ROOT, leaf)[0])


def _drifted(rel: str) -> bool:
    current = _oracle._regular(ROOT, rel)
    return current is None or _oracle._sha_file(current) != _sealed_digest(rel)


# ── commands: before the reviewer ────────────────────────────────────────────


def ready(leaf: str) -> int:
    """Only the copy an earlier round took, or a rejected verdict, explains a drift; any
    other change of a sealed oracle still stops the gate."""
    rejected = (
        _harness.read_verdict(ROOT / f"progress/plan_review_{leaf}.md") == "CHANGES_REQUESTED"
    )
    copies = {rel: _take(leaf, rel, rejected) for rel in _declared(leaf)}
    kept = {rel for rel, copy in copies.items() if copy is not None}
    problems = _migrate.ready_problems(ROOT, leaf, kept)
    if not problems:
        problems = [
            f"{leaf}: no verified copy of {rel} could be kept for the reviewer"
            for rel in copies
            if rel not in kept or _oracle._regular(ROOT, rel) is None
        ]
    for problem in problems:
        say("FAIL", problem, sys.stderr)
    return 1 if problems else 0


def drift(leaf: str) -> int:
    return 0 if any(_drifted(rel) for rel in _declared(leaf)) else 1


def _names(rel: str, copy: Copy) -> list[str]:
    after = _oracle._file_bytes(ROOT / rel)
    return _oracle._changed_names(rel, copy.path.read_bytes(), after)


def describe(leaf: str) -> int:
    for rel in _declared(leaf):
        copy = _kept(leaf, rel)
        if copy is None:
            say("FAIL", f"{leaf}: no verified copy of {rel}", sys.stderr)
            return 1
        base = " (the last committed version: no copy of the sealed one exists)"
        names = ", ".join(_names(rel, copy))
        print(
            f"  - {rel}: copy {copy.path}{base if copy.committed else ''}"
            + (f"; differs now in: {names}" if names else "")
        )
    return 0


def digest(leaf: str) -> int:
    paths = {rel: _oracle._regular(ROOT, rel) for rel in _declared(leaf)}
    lines = [
        f"{_oracle._sha_file(path) if path else 'not-a-regular-file'}  {rel}\n"
        for rel, path in paths.items()
    ]
    print(_oracle._sha_bytes("".join(lines).encode("utf-8")))
    return 0


# ── commands: after the reviewer ─────────────────────────────────────────────


def _unnamed(leaf: str, rel: str, leads: list[str]) -> list[str]:
    """What the verdict does not account for in `rel`: an entry counts when its lead names
    both the file and the changed name (tests of two oracles often share theirs)."""
    copy = _kept(leaf, rel)
    if copy is None:
        return [f"{rel} (no verified copy of the version it replaces)"]
    mine = "\n".join(lead for lead in leads if _oracle._named(PurePosixPath(rel).name, lead))
    return [f"{rel}: {name}" for name in _names(rel, copy) if not _oracle._named(name, mine)]


def _record_problems(leaf: str, declared: list[str]) -> list[str]:
    """What the seal refuses in the active migration record of <leaf>."""
    record, problems = _migrate._read_record(ROOT, leaf)
    if problems:
        return list(problems)
    if sorted(record["paths"]) != declared:
        return [f"{leaf}: the migration record does not match its approved migrates:"]
    manifests = _migrate._manifests(ROOT)
    return [
        problem
        for rel, entry in record["paths"].items()
        if _migrate._sha256(ROOT / rel) != entry["new"]
        for problem in _migrate._moved_problems(ROOT, leaf, rel, record, manifests)
    ]


def _unsealable(leaf: str, declared: list[str]) -> list[str]:
    """Why the seal would refuse this approval whatever its verdict says."""
    problems = list(_migrate._declared(ROOT, leaf)[1])
    if not declared:
        return problems
    if _migrate.record_path(ROOT, leaf).exists():
        problems += _record_problems(leaf, declared)
    elif not _migrate.archives(ROOT, leaf):
        problems += [
            f"{rel} is in migrates: but was not changed" for rel in declared if not _drifted(rel)
        ]
    manifests = _migrate._manifests(ROOT)
    own = ROOT / "progress" / f"acceptance_{leaf}.sha256"
    others = _migrate._changed(ROOT, manifests, own) - set(declared)
    return problems + [
        f"{rel} changed but is not in the approved migrates: of {leaf}" for rel in sorted(others)
    ]


def accounted(leaf: str, verdict: str) -> int:
    declared = _declared(leaf)
    text = _oracle._read(ROOT / verdict)
    if text is None:
        say("FAIL", f"migrated oracles of {leaf}: {verdict} is missing or not UTF-8 text")
        return 1
    if _harness.read_verdict(ROOT / verdict) != "PLAN_APPROVED":
        return 0
    refused = _unsealable(leaf, declared)
    for problem in refused:
        say("FAIL", f"migrated oracles of {leaf}: {problem}")
    if refused:
        return 1
    leads = _oracle._oracle_changes(text).splitlines()
    missing = [item for rel in declared for item in _unnamed(leaf, rel, leads)]
    for item in missing:
        say(
            "FAIL",
            f"migrated oracle of {leaf}: {item} differs from the version it replaces and no "
            f"entry of `## Oracle changes` in {verdict} names the file and it",
        )
    if declared and not missing:
        say("OK", f"migrated oracles of {leaf}: every change is accounted for")
    return 1 if missing else 0


def _superseded(leaf: str, rel: str) -> str:
    """The diff from each copy kept in this re-plan to the version just sealed."""
    after = (ROOT / rel).read_text(encoding="utf-8")
    out: list[str] = []
    for folder in sorted((_store(leaf) / PurePosixPath(rel).name).glob("*")):
        copy = _stored(leaf, folder.name, rel)
        if copy is not None:
            out += difflib.unified_diff(
                copy.read_text(encoding="utf-8").splitlines(keepends=True),
                after.splitlines(keepends=True), f"a/{rel}", f"b/{rel}",
            )  # fmt: skip
    return "".join(line if line.endswith("\n") else line + "\n" for line in out)


def history(leaf: str) -> int:
    declared = _declared(leaf)
    if not declared:
        return 0
    if _harness.read_verdict(ROOT / f"progress/plan_review_{leaf}.md") != "PLAN_APPROVED" or any(
        _drifted(rel) for rel in declared
    ):
        say("FAIL", f"migrated oracles of {leaf}: not approved and re-sealed; nothing written")
        return 1
    body = "".join(_superseded(leaf, rel) for rel in declared)
    if body:
        target = ROOT / "progress" / "review_history" / f"{leaf}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(f"\n## Superseded migrated oracles (re-plan)\n\n```diff\n{body}```\n")
    return drop(leaf)


def drop(leaf: str) -> int:
    store = _store(leaf)
    if not _linked(leaf, store):
        shutil.rmtree(store, ignore_errors=True)
    return 0


def put_back(leaf: str) -> int:
    """As _oracle.py replan-record does with the own oracle, and for the same reason."""
    if not _oracle.refused_approval(leaf):
        return 0
    drifted = [rel for rel in _declared(leaf) if _drifted(rel)]
    sealed = {rel: _stored(leaf, _sealed_digest(rel) or "", rel) for rel in drifted}
    current = {rel: _oracle._regular(ROOT, rel) for rel in drifted}
    if missing := [rel for rel in drifted if sealed[rel] is None or current[rel] is None]:
        say(
            "FAIL", f"{leaf}: not put back, with no verified copy: {', '.join(missing)}", sys.stderr
        )
        return 1
    if drifted:
        _oracle.keep_refused(leaf, {rel: p.read_bytes() for rel, p in current.items() if p})
    for rel, copy in sealed.items():
        if copy is not None:
            _migrate._write_bytes(ROOT / rel, copy.read_bytes())
    return 0


COMMANDS: dict[str, Callable[[str], int]] = {
    "ready": ready,
    "drift": drift,
    "describe": describe,
    "digest": digest,
    "history": history,
    "drop": drop,
    "put-back": put_back,
}


def _run(args: list[str]) -> int | None:
    if len(args) < 2 or not _oracle.RE_LEAF.match(args[1]):
        return None
    if args[0] == "accounted" and len(args) == 3:
        return accounted(args[1], args[2])
    command = COMMANDS.get(args[0])
    return command(args[1]) if command and len(args) == 2 else None


def main(argv: list[str]) -> int:
    os.chdir(ROOT)
    _oracle._project_git_only()
    try:
        rc = _run(argv)
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        say("FAIL", f"migrated oracles: {type(exc).__name__}: {exc}", sys.stderr)
        return 2  # the gate reads it as "cannot tell": fail closed
    if rc is None:
        print(__doc__, file=sys.stderr)
        return 2
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
