"""Oracle migration: a subtask rewriting sealed acceptance tests of other subtasks.

Every acceptance manifest (progress/acceptance_<id>.sha256) must keep matching its
files, so a change of behaviour covered by another subtask's oracle (a done one too)
has one sanctioned path, enforced here:

  issue gate     the approved `migrates:` lists are frozen in
                 progress/issue_migrations_<ISS-n>.json (listed in the issue seal)
  task gate      (issue #149) the same for the subtasks N.M.K of task N.M, in
                 progress/task_migrations_<N.M>.json (listed in the task seal),
                 written only when some spec of the task declares `migrates:` (or
                 an earlier approval froze a list), with their `reruns:` under the key
                 `reruns` when some spec has one; a task re-gate whose lists
                 contradict a migration record fails closed (`stale_records`)
  plan gate      before Codex runs: every declared file exists, is sealed by at least
                 one manifest and still matches it, unless a rejected round of this gate
                 rewrote it and a verified copy of the sealed version exists
                 (`_migrate_replan.py ready`)
  PLAN_APPROVED  the changed sealed files must be exactly the declared ones; the
                 complete record progress/oracle_migrations/<leaf>.json (old and new
                 hash of each file) is written atomically first, then every owner
                 manifest is rewritten (temp file + rename). A retry finishes an
                 interrupted seal only from a complete record whose new hashes still
                 match the files.
  issue re-gate  (issue #30) a fresh ISSUE_APPROVED that changes a subtask's list
                 supersedes its record: every affected record of the issue is
                 validated first, then archived as <leaf>.superseded-<k>.json and
                 removed (`supersede`). The next fresh PLAN_APPROVED rebuilds it from
                 the archives, newest first per path (`seal` with `fresh`).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

import _harness
import _plan_seal

Problems = list[str]
RERUNS = "reruns"  # the key of a task snapshot that holds the `reruns:` lists; no leaf id


def snapshot_path(root: Path, owner: str) -> Path:
    """The frozen `migrates:` lists of an issue (ISS-n) or a task (N.M)."""
    kind = "issue" if _harness.RE_ISSUE_ID.match(owner) else "task"
    return root / "progress" / f"{kind}_migrations_{owner}.json"


def record_path(root: Path, leaf: str) -> Path:
    return root / "progress" / "oracle_migrations" / f"{leaf}.json"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_atomic(path: Path, text: str) -> None:
    _write_bytes(path, text.encode("utf-8"))


def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def archives(root: Path, leaf: str) -> list[tuple[int, Path]]:
    """The superseded records of <leaf>, oldest (k = 1) first."""
    pattern = re.compile(rf"^{re.escape(leaf)}\.superseded-([1-9]\d*)\.json$")
    folder = record_path(root, leaf).parent
    found = [(int(m[1]), p) for p in folder.glob("*.json") if (m := pattern.match(p.name))]
    return sorted(found)


def _leaf(leaf: str) -> dict[str, Any] | None:
    return next((s for s in _harness.leaves() if s["id"] == leaf), None)


def owner_lists(owner: str) -> dict[str, list[str]]:
    """The declared `migrates:` of every subtask of <owner> (issue ISS-n or task N.M)."""
    return {
        str(s["id"]): list(s["migrates"])
        for s in _harness.leaves()
        if _harness.parse_id(str(s["id"]))[1] == owner and s.get("migrates")
    }


def write_snapshot(root: Path, owner: str, lists: dict[str, list[str]] | None = None) -> None:
    """Freeze the `migrates:` of every subtask of <owner> (at its ISSUE_APPROVED or
    TASK_APPROVED seal); `lists` when the caller already read them."""
    if lists is None:
        lists = owner_lists(owner)
    reruns = {
        str(s["id"]): list(s["reruns"])
        for s in _harness.leaves()
        if s.get("reruns") and _harness.parse_id(str(s["id"])) == ("task", owner)
    }
    frozen = {**lists, RERUNS: reruns} if reruns else lists
    text = json.dumps(frozen, indent=2, sort_keys=True) + "\n"
    _write_atomic(snapshot_path(root, owner), text)


def stale_records(root: Path, owner: str, lists: dict[str, list[str]]) -> Problems:
    """A task re-gate (issue #149) never supersedes: every active migration record of
    a subtask of <owner> must hold exactly the list approved now, else fail closed."""
    mine = re.compile(rf"^({re.escape(owner)}\.\d+)\.json$")
    problems: Problems = []
    for path in sorted((root / "progress" / "oracle_migrations").glob("*.json")):
        found = mine.match(path.name)
        if found is None:
            continue
        leaf = found[1]
        record, bad = _read_record(root, leaf)
        if bad:
            problems += bad
        elif sorted(record["paths"]) != sorted(lists.get(leaf, [])):
            problems.append(
                f"{leaf}: its migration record does not match the list approved now "
                "(a migrated oracle is not un-migrated by a re-gate)"
            )
    return problems


def _owner_seal(root: Path, owner: str) -> Path:
    if _harness.RE_ISSUE_ID.match(owner):
        return _plan_seal.issue_manifest(root, owner)
    return _plan_seal.task_manifest(root, owner)


def _snapshot(root: Path, leaf: str) -> tuple[dict[str, Any] | None, Problems]:
    """The lists frozen for the issue or task of <leaf> (None when it has no snapshot). A
    snapshot counts only as its issue or task seal lists it (Codex review of #149)."""
    owner = _harness.parse_id(leaf)[1]
    path = snapshot_path(root, owner)
    if not path.is_file():
        return None, []
    rel = path.relative_to(root).as_posix()
    text = path.read_text(encoding="utf-8")
    seal = _owner_seal(root, owner)
    sealed = _plan_seal.read(seal).get(rel) if seal.is_file() else None
    lists = json.loads(text) if sealed == _plan_seal._digest(text) else None
    if not isinstance(lists, dict) or not isinstance(lists.get(leaf, []), list):
        return None, [f"{leaf}: {rel} does not match its seal (re-run its {owner} gate)"]
    return lists, []


def approved(root: Path, leaf: str) -> tuple[list[str] | None, Problems]:
    """The frozen `migrates:` of <leaf> (None when its issue or task has no snapshot)."""
    lists, problems = _snapshot(root, leaf)
    return None if lists is None else [str(e) for e in lists.get(leaf, [])], problems


def _reruns_problems(root: Path, leaf: str, item: dict[str, Any] | None) -> Problems:
    """The task gate left the `reruns:` of <leaf> out of its run because the code gate will
    run them: a list changed since then, while the spec is open, would drop them."""
    lists, _ = _snapshot(root, leaf)
    frozen = (lists or {}).get(RERUNS, {}).get(leaf, [])
    if sorted(item.get("reruns") or [] if item else []) == sorted(frozen):
        return []
    return [f"{leaf}: reruns: differs from the list approved at its task gate"]


def _approved(root: Path, leaf: str) -> list[str] | None:
    """The frozen list of <leaf>, or None when there is no valid snapshot."""
    return approved(root, leaf)[0]


def _manifests(root: Path) -> dict[Path, dict[str, str]]:
    """Every acceptance manifest -> {path: digest}."""
    out: dict[Path, dict[str, str]] = {}
    for manifest in sorted((root / "progress").glob("acceptance_*.sha256")):
        entries = {}
        for line in manifest.read_text(encoding="utf-8").splitlines():
            if line.strip():
                digest, rel = line.split(maxsplit=1)
                entries[rel] = digest
        out[manifest] = entries
    return out


def _owners(manifests: dict[Path, dict[str, str]], rel: str) -> list[Path]:
    return [m for m, entries in manifests.items() if rel in entries]


def _declared(root: Path, leaf: str) -> tuple[list[str], Problems]:
    item = _leaf(leaf)
    declared = list(item["migrates"]) if item else []
    frozen, problems = approved(root, leaf)
    issue = _harness.parse_id(leaf)[0] == "issue"
    if problems:
        return declared, problems
    if declared and frozen is None:
        if issue:
            return declared, [f"{leaf}: migrates: without an approved issue snapshot"]
        return declared, [f"{leaf}: migrates: without a list approved at its task gate"]
    if frozen is not None and sorted(declared) != sorted(frozen):
        gate = "the issue gate" if issue else "its task gate"
        return declared, [f"{leaf}: migrates: differs from the list approved at {gate}"]
    if issue:
        return declared, []
    return declared, _reruns_problems(root, leaf, item) + _not_done_owners(root, leaf, declared)


def _not_done_owners(root: Path, leaf: str, declared: list[str]) -> Problems:
    """Task lane (issue #149): only oracles of done (or baseline) subtasks; any other
    sealed oracle changes through its own subtask's re-plan."""
    status = {str(s["id"]): str(s["status"]) for s in _harness.leaves()}
    manifests = _manifests(root)
    problems: Problems = []
    for rel in declared:
        for manifest in _owners(manifests, rel):
            owner = manifest.name.removeprefix("acceptance_").removesuffix(".sha256")
            if owner != leaf and status.get(owner) not in ("done", "baseline"):
                problems.append(f"{leaf}: {rel} is sealed by {owner}, which is not done")
    return problems


def assumable(root: Path, leaf: str) -> list[str]:
    """The oracles the plan gate's counterfactual run may read as sealed
    (HARNESS_ASSUME_APPROVED=migrates:<leaf>): the approved `migrates:`, or none at all
    when the list is not exactly the approved one."""
    declared, problems = _declared(root, leaf)
    return [] if problems else declared


def replaced(root: Path, leaf: str, rel: str, sealed: str) -> set[str]:
    """The digests `rel` had before <leaf> migrated it to `sealed`, as its migration
    record (or a superseded one) names them."""
    found: set[str] = set()
    for path in (record_path(root, leaf), *(p for _, p in archives(root, leaf))):
        record = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        entry = record.get("paths", {}).get(rel) if record.get("complete") else None
        if entry and entry["new"] == sealed:
            found.add(str(entry["old"]))
    return found


def ready_problems(root: Path, leaf: str, kept: set[str]) -> Problems:
    """Plan-gate precondition: the declared oracles exist, are sealed and untouched; one
    in `kept` (a verified copy of its sealed version exists) may differ from its seal."""
    declared, problems = _declared(root, leaf)
    manifests = _manifests(root)
    for rel in declared:
        target = root / rel
        owners = _owners(manifests, rel)
        if not target.is_file():
            problems.append(f"{leaf}: {rel} does not exist")
        elif not owners:
            problems.append(f"{leaf}: {rel} is not sealed by any acceptance manifest")
        elif rel not in kept and any(manifests[m][rel] != _sha256(target) for m in owners):
            problems.append(
                f"{leaf}: {rel} no longer matches its seal, and no rejected round of its plan "
                "gate left a verified copy of the sealed version (the human decides)"
            )
    return problems


def _changed(root: Path, manifests: dict[Path, dict[str, str]], own: Path) -> set[str]:
    return {
        rel
        for manifest, entries in manifests.items()
        if manifest != own
        for rel, digest in entries.items()
        if not (root / rel).is_file() or _sha256(root / rel) != digest
    }


def _new_record(root: Path, leaf: str, declared: list[str], own: Path) -> Problems:
    manifests = _manifests(root)
    changed = _changed(root, manifests, own)
    problems = [
        f"{rel} changed but is not in the approved migrates: of {leaf}"
        for rel in sorted(changed - set(declared))
    ]
    problems += [
        f"{rel} is in migrates: but was not changed" for rel in sorted(set(declared) - changed)
    ]
    if problems:
        return problems
    paths = {
        rel: {
            "old": next(manifests[m][rel] for m in _owners(manifests, rel)),
            "new": _sha256(root / rel),
            "owners": [m.relative_to(root).as_posix() for m in _owners(manifests, rel)],
        }
        for rel in sorted(declared)
    }
    record = {"leaf": leaf, "complete": True, "paths": paths}
    _write_atomic(record_path(root, leaf), json.dumps(record, indent=2) + "\n")
    return []


def _check_record(root: Path, leaf: str, declared: list[str]) -> tuple[Any, Problems]:
    try:
        record = json.loads(record_path(root, leaf).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, [f"{leaf}: unreadable migration record (re-run its plan gate)"]
    if not record.get("complete") or "paths" not in record:
        return None, [f"{leaf}: incomplete migration record (re-run its plan gate)"]
    if sorted(record["paths"]) != sorted(declared):
        return None, [f"{leaf}: the migration record does not match its approved migrates:"]
    problems = [
        f"{rel} no longer matches the migration record of {leaf} (re-run its plan gate)"
        for rel, entry in record["paths"].items()
        if not (root / rel).is_file() or _sha256(root / rel) != entry["new"]
    ]
    return record, problems


def _revise(
    root: Path, leaf: str, declared: list[str], own: Path, fresh: dict[str, str]
) -> Problems:
    """A fresh re-plan (issue #125) that corrects an oracle <leaf> already migrated: the
    record keeps each path's first old hash and owners and takes the new bytes, only
    when every declared file holds the hash the plan ticket bound, the record is the
    approved list, its owners still hold its new hashes and nothing else sealed changed.
    Anything else is left to `_check_record` (fail closed)."""
    record, problems = _read_record(root, leaf)
    if problems or sorted(record["paths"]) != sorted(declared):
        return []
    if any(not (root / rel).is_file() or fresh.get(rel) != _sha256(root / rel) for rel in declared):
        return []
    manifests = _manifests(root)
    moved = {rel for rel, e in record["paths"].items() if _sha256(root / rel) != e["new"]}
    if not moved:
        return []
    problems = [
        p for rel in sorted(moved) for p in _moved_problems(root, leaf, rel, record, manifests)
    ]
    if problems:
        return problems
    others = _changed(root, manifests, own) - set(declared)
    if others:
        return [
            f"{rel} changed but is not in the approved migrates: of {leaf}"
            for rel in sorted(others)
        ]
    for rel in moved:
        record["paths"][rel]["new"] = _sha256(root / rel)
    _write_atomic(record_path(root, leaf), json.dumps(record, indent=2) + "\n")
    return []


def _moved_problems(
    root: Path, leaf: str, rel: str, record: Any, manifests: dict[Path, dict[str, str]]
) -> Problems:
    entry = record["paths"][rel]
    if _sha256(root / rel) == entry["old"]:  # not a migration any more (Codex R2)
        return [f"{rel} is back to its sealed bytes: drop it from the migrates: of {leaf}"]
    if _rel_owners(root, manifests, rel) != sorted(entry["owners"]) or any(
        manifests[root / o].get(rel) != entry["new"] for o in entry["owners"]
    ):
        return [f"{rel}: its owner manifests changed since the migration record of {leaf}"]
    return []


def _rewrite_owners(root: Path, record: Any) -> None:
    for rel, entry in record["paths"].items():
        for owner in entry["owners"]:
            manifest = root / owner
            lines = manifest.read_text(encoding="utf-8").splitlines()
            out = [
                f"{entry['new']}  {rel}" if line.split(maxsplit=1)[1:] == [rel] else line
                for line in lines
                if line.strip()
            ]
            _write_atomic(manifest, "\n".join(out) + "\n")


def seal(root: Path, leaf: str, own: Path, fresh: dict[str, str] | None = None) -> Problems:
    """Re-seal the oracles <leaf> migrated (call at its PLAN_APPROVED, before its own seal).
    `fresh`: the migrated-file hashes of a valid plan ticket (see _supersede.py)."""
    declared, problems = _declared(root, leaf)
    if problems:
        return problems
    if not record_path(root, leaf).exists() and archives(root, leaf):
        problems = _from_archives(root, leaf, declared, own, fresh)
        if problems or not declared:
            return problems
    elif not declared:
        return []
    if not record_path(root, leaf).exists():
        problems = _new_record(root, leaf, declared, own)
    elif fresh is not None:
        problems = _revise(root, leaf, declared, own, fresh)
    if problems:
        return problems
    record, problems = _check_record(root, leaf, declared)
    if problems:
        return problems
    _rewrite_owners(root, record)
    return []


# ── issue #30: supersede at the issue gate, rebuild at the plan gate ─────────


def _read_record(root: Path, leaf: str) -> tuple[Any, Problems]:
    try:
        record = json.loads(record_path(root, leaf).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, [f"{leaf}: unreadable migration record (re-run its plan gate)"]
    if not isinstance(record, dict) or not record.get("complete") or "paths" not in record:
        return None, [f"{leaf}: incomplete migration record (re-run its plan gate)"]
    return record, []


def _rel_owners(root: Path, manifests: dict[Path, dict[str, str]], rel: str) -> list[str]:
    return sorted(m.relative_to(root).as_posix() for m in _owners(manifests, rel))


def _unchanged(root: Path, manifests: dict[Path, dict[str, str]], rel: str, entry: Any) -> bool:
    """`rel` still holds `entry`'s new hash: the file, the same owners, every owner entry."""
    target = root / rel
    return (
        target.is_file()
        and _sha256(target) == entry["new"]
        and _rel_owners(root, manifests, rel) == sorted(entry["owners"])
        and all(manifests[root / o].get(rel) == entry["new"] for o in entry["owners"])
    )


def _validate_old(
    root: Path, leaf: str, record: Any, manifests: dict[Path, dict[str, str]]
) -> Problems:
    problems: Problems = []
    for rel, entry in record["paths"].items():
        target = root / rel
        if not target.is_file() or _sha256(target) != entry["new"]:
            problems.append(f"{leaf}: {rel} changed since its migration record")
        elif _rel_owners(root, manifests, rel) != sorted(entry["owners"]):
            problems.append(f"{leaf}: {rel}: its owners changed since its migration record")
        else:
            digests = [manifests[root / o].get(rel) for o in entry["owners"]]
            if entry["old"] in digests:
                return [f"{leaf}: interrupted migration seal; finish it before re-gating the issue"]
            if any(d != entry["new"] for d in digests):
                problems.append(f"{leaf}: {rel}: an owner manifest holds an unexpected digest")
    return problems


def _archive(root: Path, leaf: str) -> None:
    """Archive the active record (reused when the newest archive has its bytes), then
    remove it: a crash at any point is finished by re-running the gate's seal."""
    active = record_path(root, leaf)
    data = active.read_bytes()
    found = archives(root, leaf)
    if not found or found[-1][1].read_bytes() != data:
        k = found[-1][0] + 1 if found else 1
        _write_bytes(active.with_name(f"{leaf}.superseded-{k}.json"), data)
    active.unlink()


def supersede(root: Path, leaves: list[str], lists: dict[str, list[str]]) -> Problems:
    """At a fresh ISSUE_APPROVED: archive every record of the issue's `leaves` whose paths
    differ from the list just approved; nothing changes unless every one of them
    validates. Decides only from the caller's in-memory read (never feature_list.json)."""
    manifests = _manifests(root)
    problems: Problems = []
    stale: list[str] = []
    for leaf in leaves:
        if not record_path(root, leaf).exists():
            continue
        record, bad = _read_record(root, leaf)
        if bad:
            problems += bad
            continue
        if sorted(record["paths"]) == sorted(lists.get(leaf, [])):
            continue
        bad = _validate_old(root, leaf, record, manifests)
        problems += bad
        stale.append(leaf)
    if problems:
        return problems
    for leaf in stale:
        _archive(root, leaf)
    return []


def _from_archives(
    root: Path, leaf: str, declared: list[str], own: Path, fresh: dict[str, str] | None
) -> Problems:
    """Superseded record: rebuild only on a fresh plan ticket whose migrated-file hashes
    every declared file still has."""
    if fresh is None or any(
        not (root / rel).is_file() or fresh.get(rel) != _sha256(root / rel) for rel in declared
    ):
        return [f"{leaf}: its migration record was superseded; re-run its plan gate"]
    return _rebuild(root, leaf, declared, own)


def _rebuild(root: Path, leaf: str, declared: list[str], own: Path) -> Problems:
    """A new record from the archives of <leaf>: each declared path found in one (newest
    first) keeps its original old hash; paths of the newest archive no longer declared
    must be untouched; other declared paths are checked as in `_new_record`."""
    manifests = _manifests(root)
    olds = [json.loads(p.read_text(encoding="utf-8")) for _, p in reversed(archives(root, leaf))]
    problems: Problems = []
    paths: dict[str, Any] = {}
    for rel in sorted(declared):
        entry = next((a["paths"][rel] for a in olds if rel in a["paths"]), None)
        if entry is None:
            continue
        owners = sorted(entry["owners"])
        if _rel_owners(root, manifests, rel) != owners or any(
            manifests[root / o].get(rel) != entry["new"] for o in owners
        ):
            problems.append(f"{rel} changed since the superseded migration record of {leaf}")
            continue
        paths[rel] = {"old": entry["old"], "new": _sha256(root / rel), "owners": owners}
    for rel, entry in olds[0]["paths"].items():
        if rel not in declared and not _unchanged(root, manifests, rel, entry):
            problems.append(f"{rel} was dropped from the migrates: of {leaf} but changed")
    added = set(declared) - set(paths)
    changed = _changed(root, manifests, own) - set(paths)
    problems += [
        f"{rel} changed but is not in the approved migrates: of {leaf}"
        for rel in sorted(changed - added)
        if not any(rel in p for p in problems)
    ]
    problems += [f"{rel} is in migrates: but was not changed" for rel in sorted(added - changed)]
    if problems:
        return problems
    for rel in sorted(added):
        found = _owners(manifests, rel)
        paths[rel] = {
            "old": manifests[found[0]][rel],
            "new": _sha256(root / rel),
            "owners": [m.relative_to(root).as_posix() for m in found],
        }
    if paths:
        record = {"leaf": leaf, "complete": True, "paths": dict(sorted(paths.items()))}
        _write_atomic(record_path(root, leaf), json.dumps(record, indent=2) + "\n")
    return []
