"""Plan lint (delivery 3b, design-orchestrated.md §3.1-§3.2): the spec mistakes the
planning gates keep rejecting, caught by `make check` / `task-ready` / `issue-ready`
before Codex is called.

Checks (every open subtask: done/baseline and unchanged legacy leaves are exempt):
  - a `depends:` cycle (a subtask depending on itself included);
  - a `files:` entry shared by two open subtasks of the same task (or issue) with no
    `depends:` order between them, direct or transitive (tasks and phases already run
    in order, so only the same task or issue can interleave);
  - a criterion without its test (`- ACn | <criterion> | <test>`), or no criterion;
  - a `## Context` path that does not exist in the project (or points outside it).

Severity (user decision 2026-12-03, option A): FAIL for a subtask whose spec its
phase/task/issue gate has not sealed yet (it is being written: the gate would reject
it); WARN once that gate sealed it (work in flight in an existing project).

Spec budget (§3.2), always a WARN: a spec over ~10 KB or with more than 8 criteria
(split it), and decision or re-plan history inside the spec (the spec states the
current contract; the history stays in the verdict files and git).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal

import _harness
import _plan_seal
import sync_plan

SPEC_BUDGET_BYTES = 10 * 1024
CRITERIA_BUDGET = 8
COMPLETE = ("done", "baseline")

RE_CONTEXT = re.compile(r"^##\s+context\s*$", re.IGNORECASE)
RE_HISTORY = re.compile(
    r"^#{2,}\s+.*\b(re-?plan\w*|decisions?|history|rounds?\s+\d+)\b", re.IGNORECASE
)
RE_BULLET = re.compile(r"^\s*[-*]\s+(.*)$")
RE_TICKED = re.compile(r"`([^`]+)`")
RE_LINK = re.compile(r"\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'][^)]*[\"'])?\s*\)")
RE_SUFFIX = re.compile(r"(::.*|:\d[\d-]*|#.*|\?.*)$")
RE_NOT_PATH = re.compile(r"[\s*?\[\]{}<>‹›()|'\"=]|://")
RE_TEST_FILE = re.compile(r"^[\w.\-/]*[\w\-]\.[A-Za-z]\w*$")
RE_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")
RE_EXT = re.compile(r"\.[A-Za-z][A-Za-z0-9]{0,9}$")
RE_DIGEST = re.compile(r"^[0-9a-f]{64}$")
WRAPPERS_OPEN = "([{\"'"
WRAPPERS_CLOSE = ",.;:!?)]}\"'"
PATH_EXTENSIONS = frozenset(
    ("py", "pyi", "md", "rst", "toml", "json", "yaml", "yml", "txt", "cfg", "ini", "csv")
    + ("c", "h", "cc", "cpp", "hpp", "rs", "go", "java", "kt", "rb", "php", "cs", "swift")
    + ("sh", "mk", "lock", "sql", "js", "jsx", "ts", "tsx", "vue", "html", "css", "scss")
    + ("xml", "proto", "tf", "ipynb", "env")
)


@dataclass(frozen=True)
class Finding:
    """One problem; `ids` are the subtasks that own it (FAIL when any is unsealed)."""

    ids: tuple[str, ...]
    message: str


def _norm(rel: str) -> str:
    return _harness._normalize(rel)


def _owner(leaf: _harness.Item) -> str:
    """The task (N.M) or issue (ISS-n) a subtask belongs to."""
    return str(leaf.get("issue") or "") or str(leaf["id"]).rsplit(".", 1)[0]


def _sort_key(item_id: str) -> tuple[str, tuple[int, ...]]:
    head, _, rest = item_id.partition("-")
    numbers = rest if head == "ISS" else item_id
    return (head if head == "ISS" else "", tuple(int(p) for p in numbers.split(".")))


# ── depends: graph ───────────────────────────────────────────────────────────


def _graph(all_leaves: list[_harness.Item]) -> dict[str, list[str]]:
    """depends: edges between known subtasks. A done/baseline subtask's own depends
    are already satisfied: it adds no edge (the harness lets work on it start)."""
    known = {str(leaf["id"]) for leaf in all_leaves}
    return {
        str(leaf["id"]): []
        if leaf.get("status") in COMPLETE
        else [str(d) for d in leaf.get("depends") or [] if str(d) in known]
        for leaf in all_leaves
    }


class _Tarjan:
    """Strongly connected components, iterative (no recursion limit), linear time."""

    def __init__(self, graph: dict[str, list[str]]) -> None:
        self.graph = graph
        self.index: dict[str, int] = {}
        self.low: dict[str, int] = {}
        self.stack: list[str] = []
        self.on_stack: set[str] = set()
        self.found: list[list[str]] = []

    def run(self) -> list[list[str]]:
        for node in self.graph:
            if node not in self.index:
                self._visit(node)
        return self.found

    def _open(self, node: str) -> None:
        self.index[node] = self.low[node] = len(self.index)
        self.stack.append(node)
        self.on_stack.add(node)

    def _visit(self, start: str) -> None:
        self._open(start)
        work = [(start, iter(self.graph[start]))]
        while work:
            node, deps = work[-1]
            dep = next(deps, None)
            if dep is None:
                work.pop()
                if work:
                    parent = work[-1][0]
                    self.low[parent] = min(self.low[parent], self.low[node])
                self._close(node)
            elif dep not in self.index:
                self._open(dep)
                work.append((dep, iter(self.graph[dep])))
            elif dep in self.on_stack:
                self.low[node] = min(self.low[node], self.index[dep])

    def _close(self, node: str) -> None:
        if self.low[node] != self.index[node]:
            return
        members: list[str] = []
        while not members or members[-1] != node:
            members.append(self.stack.pop())
            self.on_stack.discard(members[-1])
        if len(members) > 1 or node in self.graph[node]:
            self.found.append(members)


def _components(graph: dict[str, list[str]]) -> list[list[str]]:
    """The groups of subtasks on a depends: cycle (a self-loop included), once each."""
    return _Tarjan(graph).run()


def _reaches(graph: dict[str, list[str]], start: str, goal: str) -> bool:
    seen: set[str] = set()
    todo = list(graph.get(start, []))
    while todo:
        node = todo.pop()
        if node == goal:
            return True
        if node not in seen:
            seen.add(node)
            todo += graph.get(node, [])
    return False


# ── spec text ────────────────────────────────────────────────────────────────


def _acceptance_lines(text: str) -> list[str] | None:
    """The raw item lines of the spec's `- acceptance:` block (None: no block)."""
    sections = sync_plan._sections(text)
    if not sections:
        return None
    meta = sync_plan._meta(sections[0][1])
    lines = meta.get("acceptance")
    return [ln for ln in lines if sync_plan.RE_ITEM.match(ln)] if isinstance(lines, list) else None


def criteria(text: str) -> int:
    return len(_acceptance_lines(text) or [])


def _test_ref(ref: str) -> bool:
    """A project-relative test file, with an optional `::<selector>`."""
    path = ref.split("::", 1)[0]
    parts = path.split("/")
    return bool(RE_TEST_FILE.match(path)) and not path.startswith("/") and ".." not in parts


def criterion_findings(sid: str, text: str) -> list[Finding]:
    """Every criterion reads `- ACn | <criterion> | <test file>[::<selector>]`: a
    project-relative test file (it need not exist yet: the implementer writes it)."""
    lines = _acceptance_lines(text)
    if not lines:
        return [Finding((sid,), f"{sid} has no acceptance: criterion (one test each)")]
    out = []
    for raw in lines:
        m = sync_plan.RE_AC.match(raw)
        if m is None or not m.group(2).strip() or not _test_ref(m.group(3).strip()):
            item = raw.strip().removeprefix("- ").strip()
            out.append(
                Finding(
                    (sid,),
                    f"{sid}: criterion without a criterion text or a test file ('{item}'): "
                    "write '- ACn | <criterion> | <test file>::<test>'",
                )
            )
    return out


def _context_lines(text: str) -> list[str]:
    out: list[str] = []
    inside = False
    for raw in text.splitlines():
        if raw.startswith("#"):
            inside = bool(RE_CONTEXT.match(raw.strip()))
            continue
        if inside:
            out.append(raw)
    return out


def _clean(token: str) -> str:
    token = token.strip().lstrip(WRAPPERS_OPEN).rstrip(WRAPPERS_CLOSE)
    return RE_SUFFIX.sub("", token).rstrip(WRAPPERS_CLOSE)


Source = Literal["link", "ticked", "prose"]


def _candidate(token: str, source: Source) -> str | None:
    """A project path, or None. A link target is a path unless it has a URI scheme;
    in prose a path has a `/` and an extension or a trailing `/`; a backticked span
    may also be a bare file name with a known extension. Absolute paths in prose and
    code spans are skipped (an API route reads the same)."""
    token = _clean(token)
    if source == "link":
        return None if not token or RE_SCHEME.match(token) else token
    if not token or RE_NOT_PATH.search(token) or token.startswith(("-", "/", "~")):
        return None
    name = token.rstrip("/").rsplit("/", 1)[-1]
    if "/" in token:
        return token if token.endswith("/") or RE_EXT.search(name) else None
    ext = name.rsplit(".", 1)[-1] if "." in name else ""
    return token if source == "ticked" and ext in PATH_EXTENSIONS else None


def context_paths(text: str) -> list[str]:
    """The paths the bullets of a `## Context` section name: local markdown link
    targets, backticked spans and words in prose. Prose, URLs, globs, routes and
    placeholders are skipped."""
    out: list[str] = []
    for raw in _context_lines(text):
        m = RE_BULLET.match(raw)
        if m is None:
            continue
        item = m.group(1)
        found = [_candidate(t, "link") for t in RE_LINK.findall(item)]
        rest = RE_LINK.sub(" ", item)
        found += [_candidate(t, "ticked") for t in RE_TICKED.findall(rest)]
        found += [_candidate(w, "prose") for w in RE_TICKED.sub(" ", rest).split()]
        out += [p for p in found if p and p not in out]
    return out


# ── one lint run ─────────────────────────────────────────────────────────────


@dataclass
class _Run:
    """One lint run over the plan: its graph, indexes and caches."""

    root: Path
    all_leaves: list[_harness.Item]
    by_id: dict[str, _harness.Item] = field(default_factory=dict)
    graph: dict[str, list[str]] = field(default_factory=dict)
    file_owners: dict[str, set[str]] = field(default_factory=dict)
    dir_owners: dict[str, set[str]] = field(default_factory=dict)
    _exempt: dict[str, bool] = field(default_factory=dict)
    _manifests: dict[Path, dict[str, str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.by_id = {str(leaf["id"]): leaf for leaf in self.all_leaves}
        self.graph = _graph(self.all_leaves)
        for leaf in self.all_leaves:
            if leaf.get("status") in COMPLETE:
                continue  # done work creates nothing more
            for rel in leaf.get("files") or []:
                path = PurePosixPath(_norm(rel))
                self.file_owners.setdefault(str(path), set()).add(str(leaf["id"]))
                for parent in path.parents:
                    if str(parent) != ".":
                        self.dir_owners.setdefault(str(parent), set()).add(str(leaf["id"]))

    def exempt(self, sid: str) -> bool:
        if sid not in self._exempt:
            leaf = self.by_id.get(sid)
            if leaf is None or leaf.get("status") in COMPLETE:
                self._exempt[sid] = True
            else:
                import _legacy  # lazy: _legacy imports _harness

                self._exempt[sid] = _legacy.is_legacy_unchanged(self.root, sid)
        return self._exempt[sid]

    def sealed(self, sid: str) -> bool:
        """Its phase/task/issue gate approved and sealed this spec already. An
        unreadable seal, or an entry that is no digest, counts as unsealed (fail
        closed)."""
        leaf = self.by_id.get(sid) or {}
        spec = str(leaf.get("spec") or "")
        owner = str(leaf.get("issue") or "") or str(leaf.get("phase") or "")
        if not spec or not owner:
            return False
        try:
            manifest = _plan_seal._owner_manifest(self.root, spec, owner)
            if manifest not in self._manifests:
                self._manifests[manifest] = _plan_seal.read(manifest) if manifest.is_file() else {}
        except (OSError, ValueError):
            return False
        entries = self._manifests[manifest]
        return bool(RE_DIGEST.match(entries.get(spec, "")))

    def strict(self, sid: str) -> bool:
        return not self.exempt(sid) and not self.sealed(sid)

    def text(self, sid: str) -> str:
        spec = str(self.by_id.get(sid, {}).get("spec") or "")
        try:
            return (self.root / spec).read_text(encoding="utf-8") if spec else ""
        except (OSError, ValueError):
            return ""

    def planned_elsewhere(self, rel: str, sid: str) -> bool:
        """Another open subtask declares `rel` in files: (or a file under it)."""
        path = _norm(rel).rstrip("/")
        owners = self.file_owners.get(path, set()) | self.dir_owners.get(path, set())
        return bool(owners - {sid})

    # ── checks ──

    def cycles(self, ids: set[str]) -> list[Finding]:
        return [
            Finding(
                tuple(members),
                f"depends: cycle among {', '.join(sorted(members, key=_sort_key))}: "
                "no order can start them",
            )
            for members in _components(self.graph)
            if ids.intersection(members)
        ]

    def shared_files(self, units: list[_harness.Item]) -> list[Finding]:
        """Two open subtasks of the same task or issue declaring one file, unordered."""
        claims: dict[tuple[str, str], list[str]] = {}
        for leaf in units:
            for rel in sorted({_norm(f) for f in leaf.get("files") or []}):
                claims.setdefault((_owner(leaf), rel), []).append(str(leaf["id"]))
        out = []
        for (_, rel), ids in sorted(claims.items()):
            for i, a in enumerate(ids):
                for b in ids[i + 1 :]:
                    if not (_reaches(self.graph, a, b) or _reaches(self.graph, b, a)):
                        out.append(
                            Finding(
                                (a, b),
                                f"{a} and {b} both declare {rel} in files: with no depends: "
                                "order between them (add one, or merge the work)",
                            )
                        )
        return out

    def context(self, sid: str, text: str) -> list[Finding]:
        """A `## Context` path exists, or another open subtask creates it."""
        out = []
        base = self.root.resolve()
        for rel in context_paths(text):
            if not (self.root / rel).resolve().is_relative_to(base):
                out.append(Finding((sid,), f"{sid}: ## Context path {rel} is outside the project"))
            elif not (self.root / rel).exists() and not self.planned_elsewhere(rel, sid):
                out.append(
                    Finding(
                        (sid,),
                        f"{sid}: ## Context path {rel} does not exist (and no other open "
                        "subtask declares it in files:)",
                    )
                )
        return out

    def findings(self, units: list[_harness.Item]) -> list[Finding]:
        open_units = [leaf for leaf in units if not self.exempt(str(leaf["id"]))]
        out = self.cycles({str(leaf["id"]) for leaf in open_units})
        out += self.shared_files(open_units)
        for leaf in open_units:
            sid = str(leaf["id"])
            text = self.text(sid)
            out += criterion_findings(sid, text) + self.context(sid, text)
        return out

    def budget(self, units: Iterable[_harness.Item]) -> list[str]:
        out = []
        for leaf in units:
            sid = str(leaf["id"])
            if not self.exempt(sid):
                out += budget_warnings(sid, self.text(sid))
        return out


def budget_warnings(sid: str, text: str) -> list[str]:
    """§3.2, always a WARN: size, criteria, and history inside the spec."""
    out = []
    size = len(text.encode("utf-8"))
    if size > SPEC_BUDGET_BYTES:
        out.append(
            f"{sid}: spec is {size / 1024:.1f} KB (budget ~{SPEC_BUDGET_BYTES // 1024} KB): "
            "split the subtask"
        )
    count = criteria(text)
    if count > CRITERIA_BUDGET:
        out.append(f"{sid}: {count} criteria (budget {CRITERIA_BUDGET}): split the subtask")
    for raw in text.splitlines():
        if RE_HISTORY.match(raw):
            out.append(
                f"{sid}: '{raw.lstrip('#').strip()}' in the spec: decisions and "
                "re-plan history stay out of it (state the current contract only)"
            )
    return out


# ── entry point ──────────────────────────────────────────────────────────────


def split(found: list[Finding], strict: Callable[[str], bool]) -> tuple[list[str], list[str]]:
    """(FAILs, WARNs): a finding fails when any subtask it names is `strict`."""
    fails = [f.message for f in found if any(strict(i) for i in f.ids)]
    warns = [f.message for f in found if not any(strict(i) for i in f.ids)]
    return fails, warns


def check(units: list[_harness.Item], root: Path) -> tuple[list[str], list[str]]:
    """(FAILs, WARNs) for `units`: unsealed open specs fail, sealed ones warn; the
    spec budget always warns."""
    run = _Run(root, _harness.leaves())
    fails, warns = split(run.findings(units), run.strict)
    return fails, warns + run.budget(units)
