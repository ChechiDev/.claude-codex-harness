#!/usr/bin/env python3
"""Explicit manifest of a close commit (Factory 1B).

The close of a subtask used to commit with `git add -A`, so anything else in the
work tree rode along. This module computes which changed paths belong to the
close of one subtask and reports the rest as a block with its reason. It never
widens the scope: a foreign path is the human's to move out, not ours to absorb.

Allowed for subtask X (N.M.K or ISS-n.k), owner O (task N.M or issue ISS-n):
  production   the spec's `files:` (normalized; a path with `..` is never allowed)
  unit tests   anything under tests/unit/ (the implementer's, not tied to one id)
  oracle       tests/acceptance/test_<X>.<ext> + progress/acceptance_<X>.sha256
  migration    (issues lane, docs/design/issues-lane.md 3.4; task lane, issue #149)
               `migrates:` lists oracle PATHS. Admitted only when the list equals the
               one frozen at the issue gate (progress/issue_migrations_ISS-n.json,
               matching plan_issue_ISS-n.sha256) or at the task gate
               (progress/task_migrations_N.M.json, matching plan_task_N.M.sha256) and
               the complete migration
               record progress/oracle_migrations/X.json holds exactly those paths: the
               declared oracles (each at the record's new hash) and the owner manifests
               the record names (canonical progress/acceptance_<id>.sha256 in HEAD,
               changed only by those digests; see _migrated). Else nothing admitted.
               The leaf's own record and its archives X.superseded-<k>.json always.
  issue draft  (decision 2026-12-03) what `issue.sh publish` leaves of the draft gate:
               progress/review_history/issue-draft.md, and the receipt
               progress/verdict_issue_draft_review.md.sha256 only while its verdict
               progress/issue_draft_review.md is not on disk (an orphan or its removal).
  plan         the leaf spec, docs/plan/PLAN.md, feature_list.json and, for an
               issue, its header docs/plan/issues/ISS-n-<slug>.md
  reference    docs/reference/X-<slug>.md
  progress     review_X.md, plan_review_X.md, impl_X.md, close_X.msg,
               review_history/X.md, current.md, history.md, pr_O.md
  concept docs docs/architecture.md, docs/conventions.md (documenter.md step 1)
  changelog    changelog.d/O.md, the owner's fragment (written at its last close;
               docs/design/releases.md §3)
  chain        the harness bookkeeping of the chain stack -> roadmap -> phase NN | issue ISS-n
               -> leaf, by exact name (issue #40): the gate verdicts (roadmap_review,
               phase_review_NN | issue_review_ISS-n) and their review_history
               (roadmap, phase-NN | ISS-n), the plan seals (plan_roadmap,
               plan_phase_NN | plan_issue_ISS-n, issue_migrations_ISS-n.json), the
               verdict receipts verdict_<verdict>.sha256 of every verdict of the chain,
               the phase file docs/plan/phase-NN-<slug>.md found on disk, and every
               path listed in the approved seal plan_phase_NN | plan_issue_ISS-n.
               The first close of a project carries the approved roadmap and phase,
               and the approved stack (issue #115): docs/stack.md, stack_review.md,
               stack.sha256, review_history/stack.md and the verdict receipt.
  task flow    (issue #62) for a task leaf N.M.K of phase NN, by exact name: the
               task gate (task_review_N.M.md, its receipt, plan_task_N.M.sha256 and
               the specs it lists, task_migrations_N.M.json, review_history/N.M.md),
               task_close_N.M.md and the
               previous task's task_close_N.(M-1).md (+ receipts), the previous
               phase's phase_close_(NN-1).md (+ receipt, review_history/(NN-1).md)
               for the first task of a phase, and task_flow_legacy_NN.json only
               while it is not in HEAD (creation only: a change to it blocks).
  legacy spec  a leaf without `spec` gets the one on disk by convention:
               docs/plan/phase-NN-<slug>/<id>-<slug>.md (or the issue's folder).
  project map  (GitHub Project mirror, opt-in) progress/project_items/<item>.json, the
               map the gates' project-sync writes. It ignores itself in git (each
               clone's own memory), so a close never sees it; an entry a project
               committed with the first releases stays tracked, and its change
               reaches git with the next close: only with [project] in harness.toml,
               only a regular file in a plain directory that is a valid entry of
               THAT Project (project_sync.
               read_entry), or the deletion of one whose HEAD blob was such an entry.
               This rule alone decides the whole progress/project_items/ namespace
               (a `files:` entry there admits nothing); anything else is foreign.

Paths are relative to the project (cwd), which may be a subdirectory of the
repository: a change outside it is reported as `:/<repo path>` and always blocks.

Usage (cwd = project root):
  python3 _close_scope.py check <id>   exit 0 in scope, 1 blocked (reasons on stderr)
  python3 _close_scope.py files <id>   same, and when in scope prints the allowed
                                       paths NUL-terminated on stdout (for `git add`)
  python3 _close_scope.py staged <id>  after `git add`: the staged Project map is what
                                       the manifest admitted (exit 1 otherwise)
  python3 _close_scope.py untracked <id>  when the subtask starts: warn on stderr of the
                                       untracked files `check` would refuse (always exit 0)
  exit 2: unknown id / git failure.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _config
import _harness
import _plan_seal
import project_sync
import sync_plan
from _status import say

RE_LEAF_ID = re.compile(r"^(?:\d+\.\d+\.\d+|ISS-\d+\.\d+)$")
# A `migrates:` entry (sync_plan.RE_ACCEPTANCE_PATH) and an owner manifest of one.
RE_MIGRATED = re.compile(r"tests/acceptance/test_[^/]+")
RE_OWNER_SEAL = re.compile(r"progress/acceptance_[^/]+\.sha256")
MAP_PREFIX = "progress/project_items/"
RE_MAP_ENTRY = re.compile(r"progress/project_items/[A-Za-z0-9_-]{1,100}\.json")
DRAFT_HISTORY = "progress/review_history/issue-draft.md"
DRAFT_RECEIPT = "progress/verdict_issue_draft_review.md.sha256"
DRAFT_VERDICT = "progress/issue_draft_review.md"
STAGED_IGNORED = {" ", "?", "!"}
FIXED = frozenset(
    {
        "docs/architecture.md",
        "docs/conventions.md",
        "docs/plan/PLAN.md",
        "feature_list.json",
        "progress/current.md",
        "progress/history.md",
    }
)


RE_PLAN_ACCOUNTING = re.compile(
    r"progress/(?:(?:plan|verdict|task_review|phase_review|issue_review|roadmap_review)_[^/]+"
    r"|review_history/[^/]+)|docs/plan/.+"
)
ADVICE_PLAN_COMMIT = (
    "if this is the approved re-gate of another target (a done sibling task or phase) "
    "or CLAUDE.md, the human makes a plan commit of exactly these paths (outside Claude) "
    "before the close, then runs close again"
)
ADVICE_MOVE_OUT = "move it out of the work tree or plan it in a subtask"
ADVICE_UNDECLARABLE = (
    "before the work goes on, the human commits them (outside Claude), ignores them in the "
    "file that `git rev-parse --git-path info/exclude` prints (a changed .gitignore must be "
    "committed too) or moves them out of the work tree"
)
ADVICE_UNTRACKED = (
    f"{ADVICE_UNDECLARABLE}; one that is part of the subtask goes in its files:, by its "
    "exact path, never a folder (claude-planner, then its gate again)"
)
OUTSIDE = ":/"  # the start of a path outside the project (_rebase)
UNTRACKED = "?"
UNTRACKED_TIMEOUT = 30.0  # seconds for the whole warning: it never hangs a gate
UNTRACKED_SHOWN = 5  # files or folders that the warning names
UNTRACKED_INDENT = " " * 8  # under the text of a [WARN] line


def _advice(path: str) -> str:
    """What to do with a path the manifest refuses: plan accounting needs the human."""
    if path == "CLAUDE.md" or RE_PLAN_ACCOUNTING.fullmatch(path):
        return ADVICE_PLAN_COMMIT
    return ADVICE_MOVE_OUT


@dataclass(frozen=True)
class Change:
    """One entry of `git status --porcelain=v1 -z`."""

    path: str
    orig: str | None
    index: str
    worktree: str

    def paths(self) -> tuple[str, ...]:
        """A rename changes its source too; a copy leaves its source untouched."""
        renamed = self.orig is not None and "R" in (self.index, self.worktree)
        return (self.path, self.orig) if renamed and self.orig else (self.path,)

    @property
    def staged(self) -> bool:
        return self.index not in STAGED_IGNORED


@dataclass(frozen=True)
class ScopeReport:
    sid: str
    allowed: tuple[str, ...]
    disallowed: tuple[str, ...]
    staged_foreign: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.disallowed and not self.staged_foreign

    def explain(self) -> list[str]:
        lines = [
            f"{path!r} changed but is outside the close manifest of {self.sid} "
            f"(not in files:, its oracle, plan, reference or progress): {_advice(path)}"
            for path in self.disallowed
        ]
        lines += [
            f"{path!r} is already staged and is foreign to {self.sid}: "
            f"unstage it (git restore --staged -- {path!r})"
            for path in self.staged_foreign
        ]
        return lines


def parse_porcelain(raw: bytes) -> list[Change]:
    """Parse `git status --porcelain=v1 -z` (renames/copies carry their source next)."""
    fields = raw.decode("utf-8", "surrogateescape").split("\0")
    out: list[Change] = []
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if not entry:
            continue
        if len(entry) < 4 or entry[2] != " ":
            raise ValueError(f"malformed git status entry: {entry!r}")
        x, y, path = entry[0], entry[1], entry[3:]
        orig = None
        if x in "RC" or y in "RC":
            if i >= len(fields) or not fields[i]:
                raise ValueError(f"rename without source: {entry!r}")
            orig = fields[i]
            i += 1
        out.append(Change(path, orig, x, y))
    return out


def _safe(rel: str) -> str | None:
    """A declared path as git prints it, or None if it is absolute or climbs out."""
    if not rel or PurePosixPath(rel).is_absolute() or ".." in PurePosixPath(rel).parts:
        return None
    return _harness._normalize(rel)


def _oracle_patterns(ident: str) -> list[str]:
    esc = re.escape(ident)
    return [rf"tests/acceptance/test_{esc}\.[^/.]+", rf"progress/acceptance_{esc}\.sha256"]


def _patterns(sid: str, owner: str, kind: str) -> re.Pattern[str]:
    esc, own = re.escape(sid), re.escape(owner)
    parts = [
        r"tests/unit/.+",
        rf"docs/reference/{esc}-[^/]+\.md",
        rf"progress/(?:review|plan_review|impl)_{esc}\.md",
        rf"progress/close_{esc}\.msg",
        rf"progress/review_history/{esc}\.md",
        rf"progress/pr_{own}\.md",
        rf"changelog\.d/{own}\.md",
        rf"progress/oracle_migrations/{esc}(?:\.superseded-[1-9]\d*)?\.json",
        *_oracle_patterns(sid),
    ]
    if kind == "issue":
        parts.append(rf"docs/plan/issues/{own}-[^/]+\.md")
    return re.compile("|".join(f"(?:{p})" for p in parts), re.DOTALL)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def _migrated(sid: str, kind: str, owner: str, leaf: dict[str, Any], root: Path | None) -> set[str]:
    """The oracles <sid> migrated and their owner manifests (issues-lane 3.4), fail-closed:
    nothing unless the declared paths are canonical oracle paths, equal the issue-gate
    snapshot (itself matching the issue seal) and the complete migration record of <sid>;
    every oracle holds the record's new hash; every owner manifest is in HEAD listing the
    oracle with its old hash and differs from HEAD only by the record's replacements."""
    raw = [str(m) for m in leaf.get("migrates") or []]
    if root is None or not _declared_ok(root, kind, owner, sid, raw):
        return set()
    paths = _record_paths(root, sid, raw)
    if paths is None or not all(_holds(root / rel, e["new"]) for rel, e in paths.items()):
        return set()
    owners = {o for entry in paths.values() for o in entry["owners"]}
    if not all(_owner_ok(root, o, paths) for o in sorted(owners)):
        return set()
    return set(paths) | owners


def _declared_ok(root: Path, kind: str, owner: str, sid: str, raw: list[str]) -> bool:
    canonical = all(_safe(m) == m and RE_MIGRATED.fullmatch(m) for m in raw)
    return bool(raw) and canonical and _snapshot_ok(root, kind, owner, sid, raw)


def _holds(target: Path, digest: str) -> bool:
    """A regular file (not a link) whose bytes hash to <digest>."""
    try:
        return not target.is_symlink() and target.is_file() and _sha256(target) == digest
    except OSError:
        return False


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _snapshot_ok(root: Path, kind: str, owner: str, sid: str, declared: list[str]) -> bool:
    """The issue- or task-gate snapshot lists exactly `declared` for <sid> and matches
    the issue or task seal."""
    if kind == "issue":
        snapshot = root / "progress" / f"issue_migrations_{owner}.json"
        seal = root / "progress" / f"plan_issue_{owner}.sha256"
    else:
        snapshot = root / "progress" / f"task_migrations_{owner}.json"
        seal = root / "progress" / f"plan_task_{owner}.sha256"
    try:
        text = snapshot.read_text("utf-8")
        sealed = _plan_seal.read(seal).get(snapshot.relative_to(root).as_posix())
        lists = json.loads(text)
    except (OSError, ValueError):
        return False
    if sealed is None or sealed != hashlib.sha256(text.encode("utf-8")).hexdigest():
        return False
    approved = lists.get(sid) if isinstance(lists, dict) else None
    return isinstance(approved, list) and sorted(map(str, approved)) == sorted(declared)


def _record_paths(root: Path, sid: str, declared: list[str]) -> dict[str, Any] | None:
    """The `paths` of the complete migration record of <sid>, when they are exactly the
    declared ones and every entry is well formed (owners: canonical manifests)."""
    record = _read_json(root / "progress" / "oracle_migrations" / f"{sid}.json")
    if not isinstance(record, dict) or record.get("complete") is not True:
        return None
    paths = record.get("paths")
    if record.get("leaf") != sid or not isinstance(paths, dict) or set(paths) != set(declared):
        return None
    for entry in paths.values():
        owners = entry.get("owners") if isinstance(entry, dict) else None
        if (
            not isinstance(owners, list)
            or not owners
            or not all(isinstance(entry.get(k), str) for k in ("old", "new"))
            or not all(
                isinstance(o, str) and _safe(o) == o and RE_OWNER_SEAL.fullmatch(o) for o in owners
            )
        ):
            return None
    return paths


def _owner_ok(root: Path, manifest: str, paths: dict[str, Any]) -> bool:
    """<manifest> is a regular file in HEAD whose bytes now are exactly the HEAD blob
    with old -> new applied to the migrated oracles the record says it owns (each listed
    once in HEAD with its old hash), as _migrate._rewrite_owners writes it."""
    target = root / manifest
    res = subprocess.run(
        ["git", "cat-file", "blob", f"HEAD:./{manifest}"],
        cwd=root,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0 or target.is_symlink() or not target.is_file():
        return False
    try:
        current = target.read_bytes()
        lines = [ln for ln in res.stdout.decode("utf-8").splitlines() if ln.strip()]
    except (OSError, UnicodeDecodeError):
        return False
    pairs = [ln.split(maxsplit=1) for ln in lines]
    listed = [pair[1] for pair in pairs if len(pair) == 2]  # noqa: PLR2004
    if len(listed) != len(lines) or len(set(listed)) != len(listed):
        return False
    old = dict((rel, digest) for digest, rel in pairs)
    owned = {rel: e for rel, e in paths.items() if manifest in e["owners"]}
    if any(old.get(rel) != e["old"] for rel, e in owned.items()):
        return False
    out = [
        f"{owned[rel]['new']}  {rel}" if rel in owned else ln
        for ln, (_, rel) in zip(lines, pairs, strict=True)
    ]
    return current == ("\n".join(out) + "\n").encode("utf-8")


def _draft_leftovers(root: Path | None) -> set[str]:
    """What `issue.sh publish` leaves of the draft gate (decision 2026-12-03)."""
    out = {DRAFT_HISTORY}
    if root is not None and not os.path.lexists(root / DRAFT_VERDICT):
        out.add(DRAFT_RECEIPT)
    return out


def _chain(sid: str, kind: str, owner: str, leaf: dict[str, Any], root: Path | None) -> set[str]:
    """Exact names of the harness bookkeeping of roadmap -> phase | issue -> leaf."""
    verdicts = ["roadmap_review.md", f"plan_review_{sid}.md", f"review_{sid}.md"]
    out = {"progress/plan_roadmap.sha256", "progress/review_history/roadmap.md"}
    # The stack step (issue #115) comes first in the chain: its file, seal and history.
    verdicts.append("stack_review.md")
    out |= {"docs/stack.md", "progress/stack.sha256", "progress/review_history/stack.md"}
    folder: Path | None = None
    seal = ""
    if kind == "issue":
        verdicts.append(f"issue_review_{owner}.md")
        out |= {
            f"progress/plan_issue_{owner}.sha256",
            f"progress/issue_migrations_{owner}.json",
            f"progress/review_history/{owner}.md",
        }
        seal = f"progress/plan_issue_{owner}.sha256"
        header = _plan_seal._issue_files(root).get(owner) if root else None
        folder = header.with_suffix("") if header else None
    else:
        pid = str(leaf.get("phase") or "")
        if re.fullmatch(r"\d{2}", pid):
            verdicts.append(f"phase_review_{pid}.md")
            seal = f"progress/plan_phase_{pid}.sha256"
            out |= {f"progress/plan_phase_{pid}.sha256", f"progress/review_history/phase-{pid}.md"}
            phase_file = _plan_seal._phase_files(root).get(pid) if root else None
            if phase_file is not None and root is not None:
                out.add(phase_file.relative_to(root).as_posix())
                folder = phase_file.with_suffix("")
    out |= _sealed(root, seal, folder)
    if kind == "task":
        out |= _task_flow(owner, str(leaf.get("phase") or ""), root, folder)
    out |= {f"progress/{v}" for v in verdicts}
    out |= {f"progress/verdict_{v}.sha256" for v in verdicts}
    if not leaf.get("spec") and folder is not None and root is not None:
        out |= {p.relative_to(root).as_posix() for p in folder.glob(f"{glob_escape(sid)}-*.md")}
    return out


def _task_flow(tid: str, pid: str, root: Path | None, folder: Path | None) -> set[str]:
    """Task-flow bookkeeping of task N.M (issue #62), exact names only."""
    m = re.fullmatch(r"(\d+)\.(\d+)", tid)
    if m is None or not re.fullmatch(r"\d{2}", pid):
        return set()
    verdicts = [f"task_review_{tid}.md", f"task_close_{tid}.md"]
    out = {
        f"progress/plan_task_{tid}.sha256",
        f"progress/task_migrations_{tid}.json",
        f"progress/review_history/{tid}.md",
    }
    before_task, before_phase = _previous(root, tid, pid)
    if before_task:
        verdicts.append(f"task_close_{before_task}.md")
    elif before_phase:
        verdicts.append(f"phase_close_{before_phase}.md")
        out.add(f"progress/review_history/{before_phase}.md")
    out |= {f"progress/{v}" for v in verdicts}
    out |= {f"progress/verdict_{v}.sha256" for v in verdicts}
    out |= _sealed(root, f"progress/plan_task_{tid}.sha256", folder)
    record = f"progress/task_flow_legacy_{pid}.json"
    if root is not None and not _in_head(root, record):
        out.add(record)
    return out


def _previous(root: Path | None, tid: str, pid: str) -> tuple[str, str]:
    """(previous task in its phase, previous phase) in the plan order of
    feature_list.json; ("", "") when it cannot be read (nothing extra admitted)."""
    try:
        data = json.loads((root / "feature_list.json").read_text("utf-8")) if root else {}
    except (OSError, ValueError):
        return "", ""
    tasks = [str(t.get("id")) for t in data.get("features", []) if t.get("phase") == pid]
    phases = [str(p.get("id")) for p in data.get("phases", [])]
    if tid in tasks and tasks.index(tid) > 0:
        return tasks[tasks.index(tid) - 1], ""
    if tid in tasks and pid in phases and phases.index(pid) > 0:
        return "", phases[phases.index(pid) - 1]
    return "", ""


def _in_head(root: Path, rel: str) -> bool:
    res = subprocess.run(
        ["git", "cat-file", "-e", f"HEAD:./{rel}"],
        cwd=root,
        capture_output=True,
        check=False,
    )
    return res.returncode == 0


def _sealed(root: Path | None, seal: str, folder: Path | None) -> set[str]:
    """The approved specs of the leaf's phase or issue, as its seal lists them: only
    files directly inside that plan folder (docs/plan/phase-NN-<slug>/<id>-<slug>.md),
    so a tampered seal cannot widen the manifest to any other path."""
    if root is None or folder is None or not seal or not (root / seal).is_file():
        return set()
    try:
        paths = _plan_seal.read(root / seal)
    except (OSError, ValueError):
        return set()
    spec = _spec_names(folder.relative_to(root).as_posix())
    return {rel for rel in paths if _safe(rel) == rel and spec.fullmatch(rel)}


def _spec_names(base: str) -> re.Pattern[str]:
    """The specs directly inside the plan folder <base>."""
    return re.compile(rf"{re.escape(base)}/(?:ISS-)?\d+(?:\.\d+)+-[a-z0-9][a-z0-9-]*\.md")


def _project_key(root: Path | None) -> str | None:
    """The configured Project (owner/number, case-folded), or None: no root, no
    [project], or a config that does not load (fail closed: the map stays foreign)."""
    if root is None:
        return None
    try:
        pcfg = _config.load_project(root)
    except (_config.ConfigError, OSError):
        return None
    return f"{pcfg.owner}/{pcfg.number}".casefold() if pcfg else None


def _map_entry_ok(root: Path, rel: str, key: str) -> bool:
    """A changed map path the close may carry: a regular file in a plain map directory
    holding a valid entry of the configured Project, or the deletion of one (its HEAD
    blob, a regular file, was such an entry)."""
    target = root / rel
    stem = PurePosixPath(rel).stem
    try:
        project_sync.map_dir(root)
        if not os.path.lexists(target):
            text = _head_regular_blob(root, rel)
            entry = project_sync.parse_entry(text, stem, rel) if text is not None else None
        elif target.is_symlink() or not target.is_file():
            entry = None
        else:
            entry = project_sync.read_entry(target)
    except (project_sync.SyncError, OSError):
        return False
    return entry is not None and entry.project.casefold() == key


def _head_regular_blob(root: Path, rel: str) -> str | None:
    """The text of <rel> in HEAD when it is a regular file there (mode 100644), else
    None (absent, a link, an executable, not text)."""
    res = subprocess.run(
        ["git", "ls-tree", "-z", "HEAD", "--", f"./{rel}"],
        cwd=root,
        capture_output=True,
        check=False,
    )
    meta = res.stdout.split(b"\t", 1)[0].split()
    if res.returncode != 0 or len(meta) != 3 or meta[0] != b"100644" or meta[1] != b"blob":  # noqa: PLR2004
        return None
    blob = subprocess.run(
        ["git", "cat-file", "blob", meta[2].decode("ascii")],
        cwd=root,
        capture_output=True,
        check=False,
    )
    if blob.returncode != 0:
        return None
    return _utf8(blob.stdout)


def _utf8(data: bytes) -> str | None:
    """Strict: project-sync never writes a map entry that is not valid UTF-8."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def staged_map_problems(root: Path) -> list[str]:
    """After `git add`, before the commit: what the index holds under the map must be
    what the manifest admitted (a clean filter, a mode or a late write could differ).
    Each staged path: a deletion of an admitted entry, or a regular blob (100644) that
    is a valid entry of the configured Project."""
    key = _project_key(root)
    res = subprocess.run(
        # --relative: project-relative names (the project may be a repo subdirectory)
        ["git", "diff", "--cached", "--relative", "--no-renames", "--name-only", "-z", "HEAD"],
        cwd=root,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0:
        return ["cannot list the staged paths"]
    staged = [p for p in res.stdout.decode("utf-8", "surrogateescape").split("\0") if p]
    mapped = [p for p in staged if p == MAP_PREFIX[:-1] or p.startswith(MAP_PREFIX)]
    return [p for p in mapped if key is None or not _staged_ok(root, p, key)]


def _staged_ok(root: Path, rel: str, key: str) -> bool:
    if not RE_MAP_ENTRY.fullmatch(rel):
        return False
    res = subprocess.run(
        ["git", "ls-files", "-s", "-z", "--", rel], cwd=root, capture_output=True, check=False
    )
    meta = res.stdout.split(b"\t", 1)[0].split()
    if res.returncode != 0:
        return False
    if not meta:  # staged deletion: HEAD held an admitted entry
        return _map_entry_ok(root, rel, key) and not os.path.lexists(root / rel)
    if meta[0] != b"100644":
        return False
    blob = subprocess.run(
        ["git", "cat-file", "blob", meta[1].decode("ascii")],
        cwd=root,
        capture_output=True,
        check=False,
    )
    try:
        entry = project_sync.parse_entry(blob.stdout.decode("utf-8"), PurePosixPath(rel).stem, rel)
    except (project_sync.SyncError, UnicodeDecodeError):
        return False
    return blob.returncode == 0 and entry.project.casefold() == key


def glob_escape(text: str) -> str:
    return re.sub(r"([*?\[])", r"[\1]", text)


class Manifest:
    """The allow-list of one subtask's close."""

    def __init__(self, sid: str, leaf: dict[str, Any], root: Path | None = None) -> None:
        if not RE_LEAF_ID.match(sid):
            raise ValueError(f"not a subtask id: {sid!r}")
        kind, owner = _harness.parse_id(sid)
        declared = [str(f) for f in leaf.get("files") or []]
        spec = str(leaf.get("spec") or "")
        exact = {_safe(rel) for rel in [*declared, spec]}
        self.exact = (exact - {None}) | FIXED | _chain(sid, kind, owner, leaf, root)
        self.exact |= _migrated(sid, kind, owner, leaf, root) | _draft_leftovers(root)
        self.pattern = _patterns(sid, owner, kind)
        self.root, self.project = root, _project_key(root)

    def allows(self, path: str) -> bool:
        if path == MAP_PREFIX[:-1] or path.startswith(MAP_PREFIX):  # only the map rule
            return self._map(path)
        return path in self.exact or self.pattern.fullmatch(path) is not None

    def _map(self, path: str) -> bool:
        return (
            self.root is not None
            and self.project is not None
            and RE_MAP_ENTRY.fullmatch(path) is not None
            and _map_entry_ok(self.root, path, self.project)
        )


def _status(root: Path) -> bytes:
    res = subprocess.run(
        [
            "git",
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=all",
            "--ignore-submodules=none",
        ],
        cwd=root,
        capture_output=True,
        check=True,
    )
    return res.stdout


def evaluate(
    sid: str, leaf: dict[str, Any], changes: list[Change], root: Path | None = None
) -> ScopeReport:
    manifest = Manifest(sid, leaf, root)
    allowed: set[str] = set()
    disallowed: set[str] = set()
    staged: set[str] = set()
    for change in changes:
        for path in change.paths():
            if manifest.allows(path):
                allowed.add(path)
                continue
            disallowed.add(path)
            if change.staged:
                staged.add(path)
    return ScopeReport(
        sid, tuple(sorted(allowed)), tuple(sorted(disallowed)), tuple(sorted(staged))
    )


def check(root: Path, sid: str, leaf: dict[str, Any]) -> ScopeReport:
    """The close scope of subtask <sid> against the work tree and index of <root>."""
    Manifest(sid, leaf)  # validate the id before touching git
    return evaluate(sid, leaf, _changes(root), root)


def _changes(root: Path) -> list[Change]:
    prefix = _prefix(root)
    return [_relative(c, prefix) for c in parse_porcelain(_status(root))]


def refused_untracked(root: Path, sid: str, leaf: dict[str, Any]) -> tuple[str, ...]:
    """The untracked files the close of <sid> would refuse, by the rule of the close. Left
    out: the specs of its own breakdown while no seal lists them (the close will)."""
    untracked = [c for c in _changes(root) if c.index == UNTRACKED]
    if not untracked:
        return ()
    refused = evaluate(sid, leaf, untracked, root).disallowed
    if _breakdown_sealed(root, leaf):
        return refused
    return tuple(p for p in refused if not _same_breakdown(p, str(leaf["spec"])))


def _same_breakdown(path: str, spec: str) -> bool:
    """<path> is a spec that the seal of the task or issue of <spec> will list too."""
    names = _spec_names(str(PurePosixPath(spec).parent))
    task_of = _plan_seal._task_of_spec
    return names.fullmatch(path) is not None and task_of(Path(path)) == task_of(Path(spec))


def _breakdown_sealed(root: Path, leaf: dict[str, Any]) -> bool:
    """A seal lists the spec of the leaf (true without a spec: nothing to wait for)."""
    spec = str(leaf.get("spec") or "")
    if not spec:
        return True
    seal = _plan_seal._owner_manifest(root, spec, str(leaf.get("issue") or leaf.get("phase") or ""))
    try:
        return spec in _plan_seal.read(seal)
    except (OSError, ValueError):
        return False


class _StalledError(Exception):
    """The warning passed its time limit. Not an OSError or a ValueError: the rule of the
    close takes those as "not admitted" and would go on."""


def _stalled(signum: int, frame: object) -> None:
    raise _StalledError(f"no answer in {UNTRACKED_TIMEOUT:g} s")


@contextmanager
def _time_limit(seconds: float) -> Iterator[None]:
    """Whatever stalls inside (any git, a read) ends in _StalledError; the git in flight is
    killed (subprocess.run does it on an exception). The close itself has no limit."""
    previous = signal.signal(signal.SIGALRM, _stalled)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def untracked_warnings(root: Path, sid: str, leaf: dict[str, Any]) -> list[str]:
    """What to say when <sid> starts about the untracked files its close would refuse: one
    text per kind of advice. Nothing without git: the close itself reports that. It never
    raises: a warning stops neither `make status` nor a gate."""
    try:
        with _time_limit(UNTRACKED_TIMEOUT):
            refused = refused_untracked(root, sid, leaf)
    except (subprocess.CalledProcessError, OSError):
        return []
    except Exception as exc:  # any surprise: said, never raised
        return [f"cannot tell which untracked files the close of {sid} will refuse: {exc!r}"]
    groups: dict[str, list[str]] = {
        ADVICE_UNTRACKED: [],
        ADVICE_UNDECLARABLE: [],
        ADVICE_PLAN_COMMIT: [],
    }
    for path in refused:
        groups[_untracked_advice(path)].append(path)
    return [
        f"the close of {sid} will refuse {len(paths)} untracked file(s) that are not in its "
        f"manifest: {_brief(paths)}\n{UNTRACKED_INDENT}{advice}"
        for advice, paths in groups.items()
        if paths
    ]


def _untracked_advice(path: str) -> str:
    if _advice(path) == ADVICE_PLAN_COMMIT:
        return ADVICE_PLAN_COMMIT
    return ADVICE_UNTRACKED if _declarable(path) else ADVICE_UNDECLARABLE


def _declarable(path: str) -> bool:
    """A files: entry can admit <path>: in the project, not in the map (its rule decides
    alone), not a nested repository (`dir/` for git), and a name that a spec can hold
    (what sync_plan reads back is the same)."""
    if f"{path}/".startswith((OUTSIDE, MAP_PREFIX)) or _safe(path) != path:
        return False
    return path.isprintable() and sync_plan._files([f"  - {path}"]) == [path]


def _brief(paths: list[str]) -> str:
    """The paths in one line: a folder with several counts them, a long list is cut."""
    folders: dict[str, list[str]] = {}
    for path in paths:
        parent, slash, _ = path.rpartition("/")
        folders.setdefault(parent + slash or path, []).append(path)
    names = [
        repr(found[0]) if len(found) == 1 else f"{len(found)} files in {folder!r}"
        for folder, found in folders.items()
    ]
    more = len(names) - UNTRACKED_SHOWN
    return ", ".join(names[:UNTRACKED_SHOWN]) + (f" and {more} more" if more > 0 else "")


def _prefix(root: Path) -> str:
    """The project's path inside its repository ('' at the top, else 'sub/dir/')."""
    res = subprocess.run(
        ["git", "rev-parse", "--show-prefix"], cwd=root, capture_output=True, check=True
    )
    return res.stdout.decode("utf-8", "surrogateescape").strip()


def _rebase(path: str, prefix: str) -> str:
    """A repository path relative to the project; outside it, ':/<path>' (never allowed)."""
    if not prefix:
        return path
    return path[len(prefix) :] if path.startswith(prefix) else f"{OUTSIDE}{path}"


def _relative(change: Change, prefix: str) -> Change:
    orig = _rebase(change.orig, prefix) if change.orig is not None else None
    return Change(_rebase(change.path, prefix), orig, change.index, change.worktree)


def stageable(root: Path, paths: Iterable[str]) -> list[str]:
    """The paths `git add` can name: on disk or still in the index (the source of a
    rename already staged is in neither, and naming it would fail the pathspec)."""
    wanted = list(paths)
    res = subprocess.run(
        ["git", "ls-files", "-z", "--", *wanted],
        cwd=root,
        capture_output=True,
        check=True,
        env={**os.environ, "GIT_LITERAL_PATHSPECS": "1"},
    )
    indexed = set(res.stdout.decode("utf-8", "surrogateescape").split("\0"))
    return [p for p in wanted if p in indexed or os.path.lexists(root / p)]


def _staged_main() -> int:
    bad = staged_map_problems(Path.cwd())
    for path in bad:
        print(
            f"[FAIL] {path!r} is staged in a shape the close manifest did not admit "
            "(the Project map): unstage it",
            file=sys.stderr,
        )
    return 1 if bad else 0


def _untracked_main(sid: str) -> int:
    os.environ["GIT_OPTIONAL_LOCKS"] = "0"  # the time limit may kill git: no index.lock left
    leaf = _harness._leaf(sid)
    for text in untracked_warnings(Path.cwd(), sid, leaf) if leaf else []:
        say("WARN", text, sys.stderr)
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "staged":
        return _staged_main()
    if len(argv) == 2 and argv[0] == "untracked":
        return _untracked_main(argv[1])
    return _scope_main(argv)


def _scope_main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("check", "files"):
        print(
            "usage: _close_scope.py check|files|staged|untracked <N.M.K|ISS-n.k>", file=sys.stderr
        )
        return 2
    sid = argv[1]
    leaf = _harness._leaf(sid) if RE_LEAF_ID.match(sid) else None
    if leaf is None:
        print(f"[FAIL] subtask {sid} does not exist in docs/plan/", file=sys.stderr)
        return 2
    try:
        report = check(Path.cwd(), sid, leaf)
    except (subprocess.CalledProcessError, ValueError) as exc:
        print(f"[FAIL] cannot compute the close scope of {sid}: {exc}", file=sys.stderr)
        return 2
    for line in report.explain():
        print(f"[FAIL] {line}", file=sys.stderr)
    if not report.ok:
        return 1
    if argv[0] == "files":
        try:
            paths = stageable(Path.cwd(), report.allowed)
        except subprocess.CalledProcessError as exc:
            print(f"[FAIL] cannot list the close manifest of {sid}: {exc}", file=sys.stderr)
            return 2
        out = "".join(f"{path}\0" for path in paths)
        sys.stdout.buffer.write(out.encode("utf-8", "surrogateescape"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
