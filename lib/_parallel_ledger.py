#!/usr/bin/env python3
"""The versioned ledger of the parallel pairs, `progress/parallel.json` (docs: parallel
design, §1 and §3).

Each line commits its own record in its own branch, so an attempt that is abandoned never
reaches main, and two branches merge as the union of their records. It decides nothing
about a running pair: origin does (`_parallel_registry`). It only explains later, offline,
why a task has specs before the tasks it skipped were closed.

  parse(text), render(records)   the file
  union(*texts)                  the merge of several versions of it
  commit(record)                 write the record of this line and commit only that
  explains(tid, waiting, …)      whether a pair of <tid> skipped the open tasks <waiting>

It imports neither `_harness` nor `_parallel`, so that the plan rules can import it.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import _parallel_registry as registry

PATH = Path("progress/parallel.json")
VERSION = 1


class LedgerError(registry.RegistryError):
    """The ledger cannot be read or committed."""


@dataclass(frozen=True, order=True)
class Record:
    line: str
    other: str  # the other member of the pair
    branch: str
    attempt: str  # the token the line had in the registry
    skipped: tuple[str, ...]  # pending tasks the pair jumped over


def _parse_record(raw: object) -> Record:
    data = registry._object(raw, list(Record.__dataclass_fields__), "a record")
    skipped = registry._texts(data, "skipped")
    if not all(registry.RE_LINE.fullmatch(t) and not t.startswith("ISS-") for t in skipped):
        raise ValueError(f"bad skipped: {list(skipped)!r}")
    record = Record(
        line=registry._text(data, "line", registry.RE_LINE),
        other=registry._text(data, "other", registry.RE_LINE),
        branch=registry._text(data, "branch", registry.RE_BRANCH),
        attempt=registry._text(data, "attempt", registry.RE_TOKEN),
        skipped=skipped,
    )
    if record.line == record.other:
        raise ValueError(f"{record.line} is paired with itself")
    return record


def _parse(text: str) -> tuple[Record, ...]:
    data = registry._object(
        json.loads(text, object_pairs_hook=registry._unique), ["v", "records"], "it"
    )
    if data["v"] != VERSION:
        raise ValueError(f"it has version {data['v']!r}: update the harness on this machine")
    if not isinstance(data["records"], list):
        raise ValueError("records is not a list")
    return tuple(_parse_record(raw) for raw in data["records"])


def parse(text: str) -> tuple[Record, ...]:
    try:
        return _parse(text)
    except (ValueError, TypeError, RecursionError) as exc:
        raise LedgerError(
            f"{PATH} cannot be read: {exc}",
            "restore it from git (only the harness writes it) and run it again",
        ) from exc


def render(records: Iterable[Record]) -> str:
    rows: list[dict[str, Any]] = [asdict(record) for record in sorted(set(records))]
    return json.dumps({"v": VERSION, "records": rows}, indent=2) + "\n"


def union(*texts: str) -> str:
    return render(record for text in texts for record in parse(text))


# ── the history of the order ─────────────────────────────────────────────────


def explains(tid: str, waiting: Iterable[str], attempt: str = "") -> bool:
    """One record of <tid> itself (of that <attempt>, if given) has every task of <waiting>
    as its other line or as skipped. It never admits a kickoff: that is for the live pair
    in origin."""
    before = set(waiting)
    return any(
        r.line == tid and attempt in ("", r.attempt) and before <= {r.other, *r.skipped}
        for r in _here()
    )


# ── this branch ──────────────────────────────────────────────────────────────


def _git(*args: str) -> str:
    res = registry._git(*args)
    if res.returncode != 0:
        raise LedgerError(
            f"git {args[0]} failed, so {PATH} is not committed: {res.stderr or res.stdout}",
            "fix it and run it again",
        )
    return res.stdout


def _committed() -> tuple[Record, ...]:
    if not _git("ls-tree", "--name-only", "HEAD", "--", PATH.as_posix()).strip():
        return ()
    return parse(_git("show", f"HEAD:./{PATH.as_posix()}"))


def _staged() -> tuple[Record, ...]:
    if not _git("ls-files", "--", PATH.as_posix()).strip():
        return ()
    return parse(_git("show", f":./{PATH.as_posix()}"))


def _here() -> tuple[Record, ...]:
    """The records of the file on disk: an earlier run may have died before its commit."""
    try:
        text = PATH.read_text("utf-8")
    except FileNotFoundError:
        return ()
    except (OSError, ValueError) as exc:
        raise LedgerError(f"cannot read {PATH}: {exc}", "fix it and run it again") from exc
    return parse(text)


def _write(text: str) -> None:
    tmp = PATH.with_name(f"{PATH.name}.tmp")
    try:
        PATH.parent.mkdir(exist_ok=True)
        tmp.write_text(text, "utf-8")
        os.replace(tmp, PATH)
    except OSError as exc:
        raise LedgerError(f"cannot write {PATH}: {exc}", "fix it and run it again") from exc


def commit(record: Record) -> bool:
    """Commit <record> in the current branch, in place of an older attempt of its line, and
    nothing else of the index or the tree. False when this attempt is already committed."""
    before = _committed()
    if any((r.line, r.attempt) == (record.line, record.attempt) for r in before):
        return False
    others = [r for r in (*before, *_staged(), *_here()) if r.line != record.line]
    _write(render([*others, record]))
    path = PATH.as_posix()
    _git("add", "--", path)
    message = f"chore(parallel): pair {record.line} with {record.other}"
    _git("commit", "--quiet", "--only", "-m", message, "--", path)
    return True
