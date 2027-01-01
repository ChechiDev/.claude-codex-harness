"""Tolerated test files of an issue re-gate (issue #31).

When the issue gate's counterfactual run (#27) stays red, the gate asks this module
for the set T of test files whose failure the approval under review expects:

  - the acceptance files of every `in_progress` subtask of the issue whose plan
    verdict is PLAN_APPROVED and whose code verdict is not APPROVED;
  - every `migrates:` entry of those subtasks, only when every entry is eligible now
    (the file exists, a manifest of another subtask seals it and it still matches
    that seal). The comparison with the previously approved snapshot is skipped: a
    newly declared entry always differs until this gate approves it.

Issue #125 extends the third run to every re-gate (stack, roadmap, phase, task):
there T is the acceptance files of the open (in-progress, plan-approved, not
code-approved) subtasks, plus (issue #149) the `migrates:` entries their task or
issue gate approved (the frozen snapshot), under the same eligibility rule; an
entry not in the snapshot is never tolerated.

A first plan gate that requests changes leaves a red oracle no seal covers, and only that
gate rewrites it, after the re-gate above it is approved. So T also holds the oracle files
of an `in_progress` subtask whose plan verdict is CHANGES_REQUESTED while they were never
sealed (`_rejected_unsealed`): those files only, never its `migrates:` nor its `files:`.

A re-plan that requests changes may have rewritten a sealed oracle, which then matches no
seal until that gate approves, after the re-gate above it. Such a subtask adds its oracle to
T too, and the re-gate assumes that seal (`rewritten`), only while the oracle is byte for
byte what that round left, as its record says (_oracle.py replan-record; fly-in 3.4.5).

A task re-gate (`pending`; fly-in 3.4.17, 3.5.7) also leaves out the sealed oracles that a
pending or in-progress subtask of that task has yet to repair: a done subtask, or the code of
the one in progress, turned them red, and neither the start of a pending one nor the plan gate
that rewrites them can come before this gate approves. Only the files its spec declares, in
`migrates:` (it rewrites them) or in `reruns:` (they run one of those in a child process and do
not change), only while each is sealed by done subtasks and byte for byte as sealed, and none
at all while anything but the plan and the in-progress subtask's own work (`_its_work`) differs
from HEAD, or git ignores a source that the tests could import or compile (.py, .c, .h). A file
that does not qualify stays in the run. An approved code gate ends it: that gate ran them.

This module also lets a changed test configuration file through when it is in the
`files:` of an open subtask (never a conftest.py), and computes the cascade of the
counterfactual run (_plan_seal.cascade).

Usage: _expect_red.py <ISS-n>   (cwd = project root)
       _expect_red.py leaf      T of the open subtasks (same exit codes)
       _expect_red.py own <id>  T of a plan gate's later round: the subtask's own oracle
          files and the oracles of its approved `migrates:`
       _expect_red.py rewritten <ISS-n>|leaf  the seals a re-gate assumes because a rejected
          re-plan rewrote that oracle: `oracle:<id>`, one per line (possibly none)
       _expect_red.py pending <N.M>  what the pending and in-progress subtasks of the task
          under review have yet to repair: `migrates:<path>` or `reruns:<path>`, one per line
          (possibly none), and on stderr why any other declared file stays in the run
       _expect_red.py cascade <target>  the other pending re-gates, none above <target>,
          comma separated on one line (possibly empty); exit 2 for a malformed target
       _expect_red.py sealed <target>  exit 0 when <target> was sealed before (a
          re-gate), 1 otherwise (a first approval), 2 for a malformed target
       _expect_red.py config-ok  exit 0 with the changed test configuration files
          (one per line, possibly none) when each is in an open subtask's `files:`
          and none is a conftest.py; exit 1 with one line per refusal otherwise
       _expect_red.py c-makefile-ok  exit 0 when the C test list can be overridden exactly
  exit 0  T on stdout, one path per line (possibly empty)
  exit 3  some `migrates:` entry is ineligible or some path is unsafe: one line
          per problem on stdout, no T
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _harness
import _migrate
import _oracle
import _plan_seal
import _verdict

# Paths the gate can pass to pytest/make exactly: no whitespace, quotes, globs or `$`.
SAFE_PATH = re.compile(r"^[A-Za-z0-9._/+-]+$")
# A subtask id: N.M.K or ISS-n.k.
# What a plan change writes, which no test reads as configuration.
NOTES = ("docs/", "progress/", "changelog.d/")
NOTE_SUFFIXES = (".md", ".json", ".sha256", ".msg")  # never code: a plugin can be anywhere
# The tests an implementer writes, as its close admits them (_close_scope.py), in the two
# languages with a third run; no helper, header or included file.
RE_UNIT_TEST = re.compile(
    r"^tests/unit/(?!(?:.*/)?(?:fixtures|support)/)(?:.*/)?(?:test_[^/]+\.(?:py|c)|[^/]+_test\.py)$"
)
# The lists of a spec that a task re-gate may leave out, in this order.
REPAIRS = ("migrates", "reruns")
# What a C build reads: sources, headers and the files they include. The directories are
# those of templates-c/Makefile.
C_SUFFIXES = (".c", ".h", ".inc", ".def", ".s", ".S")
C_ROOTS = ("src", "include", "tests")
TOOLKIT = Path(__file__).resolve().parents[1]
TASK_ID = re.compile(r"^\d+\.\d+$")
LEAF_ID = re.compile(r"^(?:\d+\.\d+\.\d+|ISS-\d+\.\d+)$")
SEALS = "progress/acceptance_*.sha256"
# An approved round of the plan gate in progress/review_history/<id>.md (_pr.py record).
RE_PLAN_APPROVED = re.compile(r"^## Round \d+: plan gate, PLAN_APPROVED\b", re.MULTILINE)


def _open(root: Path, leaf: dict[str, Any]) -> bool:
    sid = str(leaf["id"])
    progress = root / "progress"
    return (
        leaf["status"] == "in_progress"
        and _harness.read_verdict(progress / f"plan_review_{sid}.md") == "PLAN_APPROVED"
        and _harness.read_verdict(progress / f"review_{sid}.md") != "APPROVED"
        and not _refused(root, sid)
    )


def _refused(root: Path, sid: str) -> bool:
    """`seal` refuses its approval, which has no right short list of checks, and no seal covers
    its oracle. One that is sealed still counts: with its oracle in no run, no gate above it
    could be approved."""
    return bool(_verdict.plan_approval_problem(root, sid)) and not _sealed_once(root, sid)


def _plain(root: Path, path: Path) -> bool:
    """<path> is itself, under <root>: no link stands in for it or for a parent."""
    return path.resolve() == root.resolve() / path.relative_to(root)


def _in_no_git_seal(root: Path, seal: str, names: list[str]) -> bool:
    """Neither the index nor the whole history of this branch holds <seal> or an acceptance
    seal that names one of <names>. An error or a cut history is not a no."""
    shallow = _git_out(root, "rev-parse", "--is-shallow-repository")
    if shallow.returncode != 0 or shallow.stdout.strip() != "false":
        return False
    log = ("--no-replace-objects", "log", "-1", "--full-history", "-m", "--format=%H")
    asked = [
        _git_out(root, "ls-files", "--", seal),
        _git_out(root, *log, "HEAD", "--", seal),
        *(_git_out(root, *log, f"-S{name}", "HEAD", "--", SEALS) for name in names),
    ]
    staged = [_git_out(root, "grep", "--cached", "-lF", "-e", n, "--", SEALS) for n in names]
    return all(res.returncode == 0 and not res.stdout.strip() for res in asked) and all(
        res.returncode == 1
        for res in staged  # git grep: 1 is "no match", 2 and up an error
    )


def _never_sealed(root: Path, sid: str) -> bool:
    """No seal ever covered the oracle of <sid>: none on disk or in git, and no plan
    approval in its review history (what a seal needs). Any doubt counts as a seal. Seals
    are searched for the file name, so no spelling of its path escapes."""
    seal = f"progress/acceptance_{sid}.sha256"
    history = root / "progress" / "review_history" / f"{sid}.md"
    if os.path.lexists(root / seal) or (
        history.is_file() and RE_PLAN_APPROVED.search(history.read_text(encoding="utf-8"))
    ):
        return False
    files = _harness.acceptance_files(root, sid)
    if not all(_plain(root, p) for p in files):
        return False
    names = [p.name for p in files]
    seals = [p.read_text(encoding="utf-8") for p in root.glob(SEALS)]
    return not any(n in text for n in names for text in seals) and _in_no_git_seal(
        root, seal, names
    )


def _rejected(root: Path, leaf: dict[str, Any]) -> bool:
    """In progress, and its last plan gate requested changes."""
    sid = str(leaf["id"])
    progress = root / "progress"
    plan_review = progress / f"plan_review_{sid}.md"
    return (
        leaf["status"] == "in_progress"
        and _plain(root, plan_review)
        and _harness.read_verdict(plan_review) == "CHANGES_REQUESTED"
    )


def _code_approved(root: Path, leaf: dict[str, Any]) -> bool:
    return _harness.read_verdict(root / f"progress/review_{leaf['id']}.md") == "APPROVED"


def _rejected_unsealed(root: Path, leaf: dict[str, Any]) -> bool:
    """Its last plan gate requested changes, its oracle was never sealed and no code approval
    exists."""
    return (
        _rejected(root, leaf)
        and not _code_approved(root, leaf)
        and _never_sealed(root, str(leaf["id"]))
    )


def _rejected_replan(root: Path, leaf: dict[str, Any]) -> bool | None:
    """Its last plan gate, a re-plan, requested changes and its oracle is what that round
    left: whether it differs from its seal. None in any other case. An earlier code approval
    asks for a green oracle only while that is the sealed one: a rewrite makes it stale, and
    only the re-seal, after this re-gate, voids it."""
    if not _rejected(root, leaf) or root.resolve() != _oracle.ROOT:
        return None
    changed = _oracle.rejected_rewrite(str(leaf["id"]))
    return None if not changed and _code_approved(root, leaf) else changed


def _leaves(iid: str | None) -> list[dict[str, Any]]:
    return [x for x in _harness.leaves() if iid is None or x.get("issue") == iid]


def rewritten(root: Path, iid: str | None) -> list[str]:
    """The seals a re-gate assumes: each one's oracle was rewritten by a rejected re-plan."""
    return [f"oracle:{x['id']}" for x in _leaves(iid) if _rejected_replan(root, x)]


def _ignored(root: Path, paths: list[Path]) -> set[Path]:
    """The paths git ignores (build products such as a C test binary)."""
    if not paths:
        return set()
    res = subprocess.run(
        ["git", "check-ignore", "--stdin"], cwd=root, text=True, capture_output=True,
        input="".join(f"{p.relative_to(root).as_posix()}\n" for p in paths), check=False,
    )  # fmt: skip
    return {root / line for line in res.stdout.splitlines() if line}


def ineligible(root: Path, leaf: str, entries: list[str], key: str = "migrates") -> list[str]:
    """Each entry of <key> that cannot be migrated now, with the reason."""
    manifests = _migrate._manifests(root)
    own = root / "progress" / f"acceptance_{leaf}.sha256"
    out = []
    for rel in entries:
        target = root / rel
        owners = [m for m in _migrate._owners(manifests, rel) if m != own]
        if not target.is_file():
            out.append(f"{leaf}: {key}: entry {rel} does not exist")
        elif not owners:
            out.append(f"{leaf}: {key}: entry {rel} is not sealed by another subtask")
        elif any(manifests[m][rel] != _migrate._sha256(target) for m in owners):
            out.append(f"{leaf}: {key}: entry {rel} no longer matches its seal")
    return out


def tolerated(root: Path, iid: str | None) -> tuple[list[str], list[str]]:
    """(T, ineligible entries). T is empty whenever an entry is ineligible. With no
    issue (issue #125), the open subtasks of any kind: their own oracles and their
    approved `migrates:` (issue #149). A subtask whose last plan gate requested changes adds
    only its own oracle: never sealed, or what that rejected re-plan left."""
    files: set[str] = set()
    problems: list[str] = []
    for leaf in _leaves(iid):
        is_open = _open(root, leaf)
        rejected = _rejected_unsealed(root, leaf) or _rejected_replan(root, leaf) is not None
        if not is_open and not rejected:
            continue
        sid = str(leaf["id"])
        own = _harness.acceptance_files(root, sid)
        skip = _ignored(root, own)
        files.update(p.relative_to(root).as_posix() for p in own if p not in skip)
        entries = [str(e) for e in leaf.get("migrates") or []] if is_open else []
        if iid is None:  # issue #149: only what its task or issue gate approved
            approved = _migrate.approved(root, sid)[0] or []
            entries = [e for e in entries if e in approved]
        problems += ineligible(root, sid, entries)
        files.update(entries)
    problems += [
        f"{rel}: path the gate cannot exclude exactly"
        for rel in sorted(files)
        if not SAFE_PATH.match(rel)
    ]
    if problems:
        return [], problems
    return sorted(files), []


def _repairable(root: Path, sid: str, key: str, rel: str) -> list[str]:
    """Why <rel>, in the <key> list of <sid>, cannot be left out: none if it can."""
    if not SAFE_PATH.match(rel):
        return [f"{sid}: {key}: entry {rel}: path the gate cannot exclude exactly"]
    problems = ineligible(root, sid, [rel], key) + _migrate._not_done_owners(root, sid, [rel])
    if not problems and not _plain(root, root / rel):
        problems = [f"{sid}: {key}: entry {rel} is a link, or under one"]
    return problems


def _names(res: subprocess.CompletedProcess[str]) -> set[str]:
    if res.returncode != 0:
        raise OSError(res.stderr.strip() or "git failed")
    return {name for name in res.stdout.split("\0") if name}


def _leads_out(path: Path) -> bool:
    """A link to a directory, other than the harness's own (install.sh), into the toolkit."""
    return path.is_symlink() and path.is_dir() and not path.resolve().is_relative_to(TOOLKIT)


def _ignored_sources(root: Path) -> set[str]:
    """The ignored files that a run of the tests can import or compile. Never what a build
    leaves (objects, binaries, dependency files), nor what an installed environment brings. A
    nested repository counts whole: git names it (`dir/`), never the sources in it."""
    listed = ("ls-files", "-o", "-i", "--exclude-standard", "-z", "--")
    sources = [f":(glob)**/*{suffix}" for suffix in (".py", *C_SUFFIXES)]
    found = _names(_git_out(root, *listed, *sources, *NOT_CONFIG))
    makefile = root / "Makefile"
    if not makefile.is_file() or not c_makefile_ok(makefile.read_text(encoding="utf-8")):
        return found  # no third run of a C project without it
    # The C Makefile compiles every .c under C_ROOTS, an environment's too, and an #include
    # can go through a link to a directory anywhere: git does not name what is behind it.
    built = _names(_git_out(root, *listed, *C_ROOTS))
    linked = built | _names(_git_out(root, *listed, ".", *NOT_CONFIG))
    return (
        found
        | {rel for rel in built if rel.endswith((*C_SUFFIXES, "/"))}
        | {rel for rel in linked if _leads_out(root / rel)}
    )


def _building(root: Path, leaf: dict[str, Any], task: str) -> bool:
    """<leaf>, of <task>, is in progress and its code gate has not approved it, whatever its
    last plan gate said: one that asks for a change of the spec leads to this re-gate again."""
    return (
        leaf["status"] == "in_progress"
        and _harness.parse_id(str(leaf["id"])) == ("task", task)
        and not _code_approved(root, leaf)
    )


def _sealed_once(root: Path, sid: str) -> bool:
    """A plan gate of <sid> approved its oracle: its seal names every file of it, which an
    empty or foreign manifest does not."""
    seal = _migrate._manifests(root).get(root / "progress" / f"acceptance_{sid}.sha256", {})
    files = _harness.acceptance_files(root, sid)
    own = {p.relative_to(root).as_posix() for p in files if p not in _ignored(root, files)}
    return bool(own) and own <= seal.keys()


def _its_work(root: Path, leaf: dict[str, Any], rel: str) -> bool:
    """<rel> is work of the in-progress <leaf>: its oracle and, once a plan gate approved it
    (before that it writes no code), its `files:`, the unit tests and its `migrates:`, these
    only as their seals have them: its plan gate re-sealed what it rewrote."""
    sid = str(leaf["id"])
    if not _plain(root, root / rel):
        return False  # git says nothing of a change behind a link
    if root / rel in _harness.acceptance_files(root, sid):
        return True
    if not _open(root, leaf) and not _sealed_once(root, sid):
        return False
    if rel in _entries(leaf, "migrates"):
        return not ineligible(root, sid, [rel])
    declared = _harness.leaf_files(sid) or []
    return rel in declared or (RE_UNIT_TEST.match(rel) is not None and (root / rel).is_file())


def _unexplained(root: Path, task: str) -> set[str]:
    """Every path that differs from HEAD, or that git hides, and can change what a run of the
    tests says: any but the plan and its notes and the work of the subtask in progress. A list
    of what is harmless, not of what could select tests: plugins, included makefiles and
    helpers have no end. OSError when git cannot tell."""
    diff = ("diff", "--name-only", "--no-renames", "--no-ext-diff", "--ignore-submodules=none",
            "--relative", "-z")  # fmt: skip
    others = ("ls-files", "-o", "--exclude-standard", "-z")
    changed = _names(_git_out(root, *diff, "HEAD")) | _names(_git_out(root, *diff, "--cached"))
    changed |= _names(_git_out(root, *others))
    working = [x for x in _harness.leaves() if _open(root, x) or _building(root, x, task)]
    harmless = {
        rel
        for rel in changed
        if (rel.startswith(NOTES) and rel.endswith(NOTE_SUFFIXES))
        or rel == _harness.FEATURES_FILE.as_posix()
        or ("/" not in rel and rel.endswith(".md"))
        or any(_its_work(root, leaf, rel) for leaf in working)
    }
    flagged = {
        line[2:]
        for line in _names(_git_out(root, "ls-files", "-v", "-z"))
        if line[0] == "S" or line[0].islower()
    }
    return (changed - harmless) | flagged | _ignored_sources(root)


def _drift(root: Path, task: str) -> list[str]:
    """Why no repair may be left out: the tree is not the last commit plus the plan and the
    work of the subtask in progress."""
    config = changed_config(root)
    try:
        found = _unexplained(root, task)
    except OSError as exc:
        return [f"the tree cannot be compared with HEAD: {exc}"]
    if config is None:
        return ["git status failed: the test configuration cannot be compared with HEAD"]
    return [f"{rel}: differs from the last commit, or git hides it" for rel in
            sorted(found | set(config))]  # fmt: skip


def _entries(leaf: dict[str, Any], key: str) -> list[str]:
    return [str(e) for e in leaf.get(key) or []]


def _in_both(leaves: list[dict[str, Any]]) -> set[str]:
    """What one spec rewrites and another says does not change: which of the two
    explains its failure, and when its code gate can be green, has no one answer."""
    rewritten_, running = ({e for x in leaves for e in _entries(x, k)} for k in REPAIRS)
    return rewritten_ & running


def pending(root: Path, task: str) -> tuple[list[str], list[str], list[str]]:
    """(migrated files, files that run one of those, reasons why any other one stays in), of
    the pending and in-progress subtasks of <task>. The second kind counts only when every
    `migrates:` of its spec does: with one that cannot be repaired, its failure has another
    cause."""
    leaves = [
        leaf
        for leaf in _harness.leaves()
        if _building(root, leaf, task)
        or (leaf["status"] == "pending" and _harness.parse_id(str(leaf["id"])) == ("task", task))
    ]
    if not any(_entries(leaf, key) for leaf in leaves for key in REPAIRS):
        return [], [], []
    problems = _drift(root, task)
    if problems:
        return [], [], problems
    both = _in_both(leaves)
    problems = [f"{rel} is in migrates: and in reruns: of two subtasks" for rel in sorted(both)]
    kept: dict[str, set[str]] = {key: set() for key in REPAIRS}
    for leaf in leaves:
        sid = str(leaf["id"])
        for key in REPAIRS:
            bad = [p for rel in _entries(leaf, key) for p in _repairable(root, sid, key, rel)]
            problems += bad
            kept[key].update(
                rel for rel in _entries(leaf, key) if not _repairable(root, sid, key, rel)
            )
            if key == "migrates" and (bad or both.intersection(_entries(leaf, key))):
                if _entries(leaf, "reruns"):
                    problems.append(f"{sid}: reruns: stays in, a migrates: entry of it does")
                break
    migrated, running = (sorted(kept[key] - both) for key in REPAIRS)
    return migrated, running, problems


def own(root: Path, leaf: str) -> tuple[list[str], list[str]]:
    """(T, problems) of the plan gate's third run (fly-in 2.3.1, 2.7.3): the leaf's own
    oracle files and those of its approved `migrates:`, all rewritten to the behaviour it
    has yet to build. A list that is not the approved one gives no T."""
    paths = _harness.acceptance_files(root, leaf)
    skip = _ignored(root, paths)
    migrated, problems = _migrate._declared(root, leaf)
    files = sorted({p.relative_to(root).as_posix() for p in paths if p not in skip} | {*migrated})
    problems += [f"{rel}: path the gate cannot exclude exactly" for rel in files
                 if not SAFE_PATH.match(rel)]  # fmt: skip
    return ([], problems) if problems else (files, [])


# ── changed test configuration (issue #125, B1-config) ───────────────────────

# What can change which tests run or how: the third run refuses any change of these
# against HEAD, except a file the open subtask declares in `files:` (its own change,
# which the reviewer then reads). A conftest.py can run code in every test: never.
CONFIG_PATHS = (
    "Makefile", "GNUmakefile", "makefile", "pyproject.toml", "setup.cfg", "tox.ini",
    "pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml", ":(glob)**/conftest.py",
)  # fmt: skip
NOT_CONFIG = (":(exclude,glob)**/.venv/**", ":(exclude,glob)**/venv/**",
              ":(exclude,glob)**/node_modules/**")  # fmt: skip


def _git_out(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}  # fmt: skip
    return subprocess.run(["git", *args], cwd=root, env=env, text=True, capture_output=True,
                          check=False)  # fmt: skip


def changed_config(root: Path) -> list[str] | None:
    """Test configuration files that differ from HEAD: changed, new, deleted or ignored
    ones (git status), and tracked ones whose content is not their HEAD blob (index
    flags such as assume-unchanged hide them from git status). None if git fails."""
    status = _git_out(root, "status", "--porcelain", "-z", "--ignored", "--untracked-files=all",
                      "--", *CONFIG_PATHS, *NOT_CONFIG)  # fmt: skip
    tracked = _git_out(root, "ls-files", "-z", "--", *CONFIG_PATHS)
    if status.returncode != 0 or tracked.returncode != 0:
        return None
    found: set[str] = set()
    records = iter(status.stdout.split("\0"))
    for record in records:
        if len(record) < 4:
            continue
        found.add(record[3:])
        if "R" in record[:2] or "C" in record[:2]:  # the next record is the source path
            found.add(next(records, ""))
    for rel in filter(None, tracked.stdout.split("\0")):
        want = _git_out(root, "rev-parse", "-q", "--verify", f"HEAD:./{rel}")
        have = _git_out(root, "hash-object", "--", rel)
        if want.returncode != 0 or have.returncode != 0 or want.stdout != have.stdout:
            found.add(rel)
    return sorted(f for f in found if f)


def config_ok(root: Path) -> tuple[list[str], list[str]]:
    """(changed configuration files allowed, refusals)."""
    changed = changed_config(root)
    if changed is None:
        return [], ["git status failed: the test configuration cannot be compared with HEAD"]
    declared: set[str] = set()
    for leaf in _harness.leaves():
        if _open(root, leaf):
            declared.update(_harness.leaf_files(str(leaf["id"])) or [])
    problems = []
    for rel in changed:
        if Path(rel).name == "conftest.py":
            problems.append(f"{rel}: a changed conftest.py is never tolerated")
        elif rel not in declared:
            problems.append(f"{rel}: changed, and not in the files: of the in-progress subtask")
    return ([], problems) if problems else (changed, [])


# A C Makefile whose test list the gate can override exactly: TESTS assigned once,
# globally, with `:=`; nothing else assigns it, no MAKECMDGOALS logic, and no include
# but harness/harness.mk (an included file could assign TESTS out of sight).
RE_TESTS_ASSIGN = re.compile(r"\bTESTS\s*(?:::?=|:::=|\+=|\?=|!=|=)|\bdefine\s+TESTS\b")
RE_GLOBAL_TESTS = re.compile(r"^TESTS\s*:=")
RE_INCLUDE = re.compile(r"^\s*-?s?include\b")


def c_makefile_ok(text: str) -> bool:
    lines = text.splitlines()
    assigns = [ln for ln in lines if RE_TESTS_ASSIGN.search(ln)]
    includes = [ln.strip() for ln in lines if RE_INCLUDE.match(ln)]
    return (
        len(assigns) == 1
        and RE_GLOBAL_TESTS.match(assigns[0]) is not None
        and "MAKECMDGOALS" not in text
        and all(ln == "include harness/harness.mk" for ln in includes)
    )


# Where the expanded test list may appear in the dry run of verify (anything else,
# a condition on it above all, means no third run):
RE_FOR = re.compile(r"\bfor\s+\w+\s+in\s+$")
RE_EMPTY = re.compile(r"\[\s+-z\s+\"$")
# a linter's plain arguments: words only, no expansion, quote, pipe or redirection.
RE_ARGS = re.compile(r"^\s*([A-Za-z0-9_./+-]+)(?:\s+[A-Za-z0-9_./+=,:-]+)*\s+$")
# Only these linters may take the list as arguments (their failures on T files show
# in the first two runs, which the reviewer accounts for).
LINTERS = {"clang-format", "cppcheck", "clang-tidy", "norminette"}


def _whitelisted(full: str, every: str, kept: str) -> bool:
    for match in re.finditer(re.escape(every), full):
        line_start = full.rfind("\n", 0, match.start()) + 1
        before = full[line_start : match.start()]
        after = full[match.end() :].split("\n", 1)[0]
        if RE_FOR.search(before) and after.startswith(";"):
            continue
        if RE_EMPTY.search(before) and after.startswith('" ]'):
            continue
        segment = re.split(r"[;&|(`{]", before)[-1]
        args = RE_ARGS.match(segment)
        if args and args[1] in LINTERS and re.match(r"\s*(?:;|\\$|$)", after):
            continue
        return False
    return True


def same_recipes(full: str, reduced: str, files: list[str], every: str, kept: str) -> bool:
    """`make -n check` with the full and the reduced TESTS. T's paths may appear in
    the full dry run only inside the expanded test list: replacing every occurrence
    of that list by the reduced one must give the reduced dry run exactly, and leave
    no path of T behind (a `$(filter …)` of TESTS, for one, fails closed)."""
    if not every or not _whitelisted(full, every, kept):
        return False
    swapped = full.replace(every, kept)
    if swapped != reduced:
        return False
    return not any(
        re.search(rf"(?<![\w./-])(?:\./)?{re.escape(f)}(?![\w./-])", swapped) for f in files
    )


def _cmd_cascade(target: str) -> int:
    try:
        print(",".join(_plan_seal.cascade(Path.cwd(), target)))
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    return 0


def _cmd_sealed(target: str) -> int:
    try:
        return 0 if _plan_seal.sealed(Path.cwd(), target) else 1
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2


def _cmd_rewritten(scope: str) -> int:
    if scope != "leaf" and not _harness.RE_ISSUE_ID.match(scope):
        print(__doc__, file=sys.stderr)
        return 2
    for target in rewritten(Path.cwd(), None if scope == "leaf" else scope):
        print(target)
    return 0


def _cmd_pending(task: str) -> int:
    if not TASK_ID.match(task):
        print(__doc__, file=sys.stderr)
        return 2
    migrated, running, problems = pending(Path.cwd(), task)
    for line in (*(f"migrates:{rel}" for rel in migrated), *(f"reruns:{rel}" for rel in running)):
        print(line)
    for line in problems:
        print(line, file=sys.stderr)
    return 0


def _cmd_config_ok() -> int:
    allowed, refused = config_ok(Path.cwd())
    for line in refused or allowed:
        print(line)
    return 1 if refused else 0


COMMANDS = {
    "cascade": _cmd_cascade,
    "sealed": _cmd_sealed,
    "rewritten": _cmd_rewritten,
    "pending": _cmd_pending,
}


def main(argv: list[str]) -> int:
    if argv[:1] == ["same-recipes"] and len(argv) == 6:
        full, reduced, tfile, every, kept = (Path(a).read_text(encoding="utf-8") for a in argv[1:])
        ok = same_recipes(full, reduced, tfile.split(), every.strip("\n"), kept.strip("\n"))
        return 0 if ok else 1
    if argv[:1] == ["c-makefile-ok"]:
        path = Path("Makefile")
        return 0 if path.is_file() and c_makefile_ok(path.read_text(encoding="utf-8")) else 1
    if len(argv) == 2 and argv[0] in COMMANDS:
        return COMMANDS[argv[0]](argv[1])
    if argv == ["config-ok"]:
        return _cmd_config_ok()
    if argv[:1] == ["own"] and len(argv) == 2 and LEAF_ID.match(argv[1]):
        files, problems = own(Path.cwd(), argv[1])
    elif argv == ["leaf"]:
        files, problems = tolerated(Path.cwd(), None)
    elif len(argv) == 1 and _harness.RE_ISSUE_ID.match(argv[0]):
        files, problems = tolerated(Path.cwd(), argv[0])
    else:
        print(__doc__, file=sys.stderr)
        return 2
    for line in problems or files:
        print(line)
    return 3 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
