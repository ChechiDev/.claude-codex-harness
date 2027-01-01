#!/usr/bin/env python3
"""Oracle execution integrity (issue #65, I4b) — WARN rollout (plan 0.5).

Sealed oracles (tests/acceptance/, sealed in progress/acceptance_<leaf>.sha256) only
prove something if the normal check selects and executes them. This module:

  evidence [--junit F] [--clog F] [--expect-red a,b]
      after a launcher run: every sealed oracle of a done/in_progress/baseline leaf
      was executed (pytest junit xunit1 nodes; the C adapter's run log), done ones
      passed and were not skipped/xfailed, C sources are not stale; and the
      selection inputs match the sealed I4 baseline.
  inventory                     the selection inputs as JSON (name -> digest).
  baseline-create --from <rev>  human: write progress/oracle_baseline.json.
  baseline-seal                 human/Codex, after review: seal it.
  red-record <leaf>             plan gate, after Codex wrote the oracle: run it
                                alone and record it collected and failing.
  red-drop <leaf>               plan gate start / rejection: drop the old record.
  red-check <leaf>              code gate: the record exists and neither the
                                oracle nor the selection inputs moved since.
  contract-propose              a selection change proposal bound to its diff hash.
  contract-review               Codex reviews the proposal (review_with_codex.sh contract).
  contract-approve <hash>       human OK: reseal the baseline when proposal, verdict,
                                approval and the current inputs share the hash.
  replan-snapshot <leaf>        re-plan (issue #125): print a directory with a copy of
                                the sealed oracle, every file verified against its
                                manifest (exit 1 if none can be made: fail closed).
  replan-history <leaf> <dir>   after the re-plan's seal: append the superseded
                                oracle's diff to the leaf's review history.
  replan-drift <leaf>           exit 0 when the oracle no longer matches its seal (an
                                earlier round of the re-plan rewrote it), 1 when it does.
  replan-accounted <leaf> <dir> <verdict>
                                a re-plan's PLAN_APPROVED names every changed test in its
                                `## Oracle changes` (exit 1 lists the ones it does not).
  replan-digest <leaf>          one digest of the current oracle files.
  replan-record <leaf> [<digest>]
                                after a re-plan's CHANGES_REQUESTED: record the oracle that
                                round left, so the re-gates above can tell it from any other
                                change (fly-in 3.4.5). Without the digest: print the change
                                and the command that confirms it (exit 1). Gate or human only.

Without a sealed baseline none of the checks is active (a note says so). Every
finding is a [WARN] with its remedy; the exit code never changes (FAIL is the
I4-fail issue). Only the contract and baseline commands return non-zero, on refusal.
"""

from __future__ import annotations

import ast
import configparser
import difflib
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _harness  # noqa: E402
import _parallel_lock  # noqa: E402
import _verdict  # noqa: E402
from _status import say  # noqa: E402

ROOT = Path(os.path.realpath(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()))
BASELINE = "progress/oracle_baseline.json"
BASELINE_SEAL = "progress/oracle_baseline.sha256"
PROPOSAL = "progress/oracle_contract.json"
CONTRACT_REVIEW = "progress/oracle_contract_review.md"
LIVE = ("done", "in_progress", "baseline")
MAKEFILES = ("GNUmakefile", "makefile", "Makefile")
INI_FILES = ("pytest.ini", ".pytest.ini")
PRUNE = frozenset(
    {".git", ".venv", "venv", "node_modules", "harness", ".claude", "__pycache__", ".harness"}
)
SELECTION_FILES = frozenset(
    {*MAKEFILES, *INI_FILES, "pyproject.toml", "setup.cfg", "tox.ini", "package.json"}
)
FIX_CONTRACT = (
    "fix: revert it, or propose it (python3 harness/_oracle.py contract-propose; "
    "./harness/review_with_codex.sh contract; the human approves with "
    "python3 harness/_oracle.py contract-approve <hash>)"
)
RE_DUMMY_GOAL = re.compile(
    r"^make(\[\d+\])?: \*\*\* No rule to make target '__harness_none__'\.\s+Stop\.$"
)
RE_INCLUDE = re.compile(r"^\s*-?(?:include|sinclude)\s+(.+)$")
RE_VERDICT = re.compile(r"\*\*Verdict:\*\*\s*([A-Z_]+)")
RE_DIFF = re.compile(r"^diff:\s*([0-9a-f]{64})\s*$", re.M)

Inventory = dict[str, str]


def warn(message: str) -> None:
    say("WARN", message)


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha_file(path: Path) -> str:
    return _sha_bytes(path.read_bytes())


def _canon(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def _git(*args: str) -> str | None:
    res = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=False)
    return res.stdout.decode("utf-8", "surrogateescape") if res.returncode == 0 else None


def _git_path(name: str) -> Path:
    out = _git("rev-parse", "--git-path", name)
    path = Path(out.strip()) if out else Path(".git") / name
    return path if path.is_absolute() else ROOT / path


# ── selection inputs ─────────────────────────────────────────────────────────


def _walk(name: str) -> list[Path]:
    found: list[Path] = []
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if d not in PRUNE)
        if name in files:
            found.append(Path(base) / name)
    return found


def _make_db_files() -> list[Path] | None:
    """MAKEFILE_LIST as make itself resolves it (variables, includes), or None."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("MAKE", "GNUMAKE", "PYTEST_")) and k not in ("MFLAGS", "TESTS")
    }
    try:
        res = subprocess.run(
            # As the real run parses it: MAKECMDGOALS=check (a goal conditional must
            # not hide an include), with a dummy goal so no recipe runs.
            ["make", "-pn", "--no-print-directory", "__harness_none__", "MAKECMDGOALS=check"],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    # The dummy goal always fails ("No rule to make target"); any other make error (a
    # missing include, a parse error) means the list may be incomplete.
    for line in res.stderr.splitlines():
        if RE_DUMMY_GOAL.match(line):
            continue
        if "No such file or directory" in line or "***" in line:
            return None
    for line in res.stdout.splitlines():
        match = re.match(r"^MAKEFILE_LIST :?= (.*)$", line)
        if match:
            return [ROOT / w for w in match.group(1).split() if (ROOT / w).is_file()]
    return None


def _lexical_includes(path: Path) -> tuple[list[Path], list[str]]:
    """(included files, variable include words) of one makefile, read as text."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return [], []
    found: list[Path] = []
    words: list[str] = []
    for line in lines:
        match = RE_INCLUDE.match(line)
        for word in match.group(1).split() if match else []:
            if word.startswith("harness/"):
                continue
            if "$" in word:
                words.append(word)
            else:
                found.extend(sorted(p for p in ROOT.glob(word) if p.is_file()))
    return found, words


def _makefiles() -> tuple[list[Path], list[str]]:
    """(makefiles, unresolved include words): what make reads (its database) plus the
    lexical includes; the toolkit's harness/harness.mk is covered by the toolkit. A
    variable include counts as unresolved only when make's database is unreadable."""
    queue = [ROOT / m for m in MAKEFILES if (ROOT / m).is_file()]
    db = _make_db_files() if queue else []
    queue.extend(db or [])
    unresolved: list[str] = [] if db is not None else ["(make database unreadable)"]
    seen: list[Path] = []
    while queue:
        path = queue.pop(0)
        if path in seen:
            continue
        seen.append(path)
        found, words = _lexical_includes(path)
        queue.extend(found)
        if db is None:
            unresolved.extend(words)
    inside = [p for p in seen if p.resolve().is_relative_to(ROOT)]
    files = [p for p in inside if not p.relative_to(ROOT).as_posix().startswith("harness/")]
    return files, unresolved


def _section(path: Path, section: str) -> str | None:
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, OSError, UnicodeDecodeError):
        return _sha_file(path)
    if not parser.has_section(section):
        return None
    return _sha_bytes(_canon(dict(parser.items(section))).encode())


def _site_packages() -> list[Path]:
    return sorted(p for p in ROOT.glob(".venv/lib/*/site-packages") if p.is_dir())


def _module_file(site: Path, module: str) -> Path | None:
    base = site.joinpath(*module.split("."))
    for cand in (base.with_suffix(".py"), base / "__init__.py"):
        if cand.is_file():
            return cand
    return None


def _plugins() -> Inventory:
    """pytest11 entry points of the project venv: dist, version, module path and
    content hash (a plugin changed under the same name moves its digest)."""
    out: Inventory = {}
    for site in _site_packages():
        for eps in sorted(site.glob("*.dist-info/entry_points.txt")):
            dist, _, version = eps.parent.name.removesuffix(".dist-info").partition("-")
            parser = configparser.ConfigParser(interpolation=None, delimiters=("=",))
            parser.optionxform = str  # type: ignore[assignment,method-assign]
            try:
                parser.read(eps, encoding="utf-8")
            except (configparser.Error, OSError, UnicodeDecodeError):
                out[f"plugin:{dist}"] = "UNRESOLVED"
                continue
            if not parser.has_section("pytest11"):
                continue
            for name, target in parser.items("pytest11"):
                module = target.split(":", 1)[0].strip()
                path = _module_file(site, module)
                if path is None:
                    out[f"plugin:{name}"] = "UNRESOLVED"
                    continue
                rel = path.relative_to(ROOT).as_posix()
                out[f"plugin:{name}"] = f"{dist}=={version} {rel} {_sha_file(path)}"
    return out


RE_PLUGINS_VAR = re.compile(r"pytest_plugins\s*=\s*(.+)")
RE_P_FLAG = re.compile(r"(?:^|\s)-p\s*([A-Za-z_][\w.]*)")
RE_MODNAME = re.compile(r"['\"]([A-Za-z_][\w.]*)['\"]")


def _python_plugins(text: str) -> tuple[set[str], bool]:
    """(names, complete) of a module's top-level `pytest_plugins` assignments, parsed as
    Python (multiline lists too). complete=False: a non-literal value or a syntax error."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set(), "pytest_plugins" not in text
    names: set[str] = set()
    complete = True
    for node in ast.walk(tree):
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            targets = [node.target]
        if not any(isinstance(t, ast.Name) and t.id == "pytest_plugins" for t in targets):
            continue
        value = getattr(node, "value", None)
        try:
            lit = ast.literal_eval(value) if value is not None else None
        except ValueError:
            complete = False
            continue
        items = [lit] if isinstance(lit, str) else lit if isinstance(lit, (list, tuple)) else []
        if not items and lit:
            complete = False
        names.update(i for i in items if isinstance(i, str))
    return names, complete


def _named_plugins(texts: list[tuple[str, bool]]) -> tuple[set[str], bool]:
    """Module names loaded by `pytest_plugins` (Python sources) or `-p name` (config and
    makefiles); complete=False when a declaration cannot be read."""
    names: set[str] = set()
    complete = True
    for text, is_python in texts:
        if is_python:
            found, ok = _python_plugins(text)
            names |= found
            complete &= ok
        else:
            for match in RE_PLUGINS_VAR.finditer(text):
                names.update(RE_MODNAME.findall(match.group(1)))
        names.update(n for n in RE_P_FLAG.findall(text) if not n.startswith("no"))
    return names, complete


def _plugin_modules(inv: Inventory, sources: list[Path]) -> None:
    texts: list[tuple[str, bool]] = []
    for path in sources:
        try:
            texts.append((path.read_text(encoding="utf-8", errors="replace"), path.suffix == ".py"))
        except OSError:
            continue
    names, complete = _named_plugins(texts)
    if not complete:
        inv["plugin-module:(pytest_plugins not a literal)"] = "UNRESOLVED"
    for name in sorted(names):
        bases = [ROOT, ROOT / "src", *_site_packages()]
        found = next((f for b in bases if (f := _module_file(b, name)) is not None), None)
        if found is None:
            inv[f"plugin-module:{name}"] = "UNRESOLVED"
        else:
            rel = found.relative_to(ROOT).as_posix()
            inv[f"plugin-module:{name}"] = f"{rel} {_sha_file(found)}"


def inventory() -> Inventory:
    inv: Inventory = {}
    makefiles, unresolved = _makefiles()
    for path in makefiles:
        inv[path.relative_to(ROOT).as_posix()] = _sha_file(path)
    for word in unresolved:
        inv[f"make-include:{word}"] = "UNRESOLVED"
    conftests = _walk("conftest.py")
    for path in conftests:
        inv[path.relative_to(ROOT).as_posix()] = _sha_file(path)
    for name in INI_FILES:
        if (ROOT / name).is_file():
            inv[name] = _sha_file(ROOT / name)
    _config_inputs(inv)
    inv.update(_plugins())
    configs = [ROOT / n for n in (*INI_FILES, "pyproject.toml", "setup.cfg", "tox.ini")]
    _plugin_modules(inv, [*conftests, *(p for p in configs if p.is_file()), *makefiles])
    return inv


def _config_inputs(inv: Inventory) -> None:
    """The pytest sections of the shared config files and the npm test scripts."""
    pyproject = ROOT / "pyproject.toml"
    if pyproject.is_file():
        try:
            tool = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("tool", {})
            pytest_cfg = tool.get("pytest") if isinstance(tool, dict) else None
            if pytest_cfg is not None:
                inv["pyproject.toml[tool.pytest]"] = _sha_bytes(_canon(pytest_cfg).encode())
        except (tomllib.TOMLDecodeError, UnicodeDecodeError):
            inv["pyproject.toml"] = _sha_file(pyproject)
    for name, section in (("setup.cfg", "tool:pytest"), ("tox.ini", "pytest")):
        if (ROOT / name).is_file():
            digest = _section(ROOT / name, section)
            if digest is not None:
                inv[f"{name}[{section}]"] = digest
    package = ROOT / "package.json"
    if package.is_file():
        try:
            scripts = json.loads(package.read_text(encoding="utf-8")).get("scripts") or {}
            tests = {k: v for k, v in scripts.items() if re.match(r"^(pre|post)?test", k)}
            if tests:
                inv["package.json[scripts.test]"] = _sha_bytes(_canon(tests).encode())
        except (ValueError, AttributeError):
            inv["package.json"] = _sha_file(package)


def selection_input(rel: str, known: Inventory | None = None) -> bool:
    """`rel` (project-relative) is a test selection input the guard reports: a known
    name, or a file the sealed inventory resolved (an included makefile, a plugin)."""
    name = Path(rel).name
    if name == "conftest.py" or rel in SELECTION_FILES or rel.endswith(".mk"):
        return True
    return any(key == rel or rel in value.split(" ") for key, value in (known or {}).items())


def _inventory_digest(inv: Inventory) -> str:
    return _sha_bytes(_canon(inv).encode())


def _selection_changes(base: Inventory, now: Inventory) -> list[str]:
    return sorted(k for k in set(base) | set(now) if base.get(k) != now.get(k))


# ── oracles ──────────────────────────────────────────────────────────────────


def oracles() -> list[tuple[str, str, str, str]]:
    """(leaf, status, rel, sealed sha) of every sealed oracle of a live leaf."""
    out: list[tuple[str, str, str, str]] = []
    try:
        leaves = _harness.leaves()
    except (OSError, ValueError, KeyError):
        return out
    for leaf in leaves:
        if leaf.get("status") not in LIVE:
            continue
        manifest = ROOT / f"progress/acceptance_{leaf['id']}.sha256"
        if not manifest.is_file():
            continue
        for line in manifest.read_text(encoding="utf-8").splitlines():
            parts = line.split(maxsplit=1)
            if len(parts) == 2:
                out.append((str(leaf["id"]), str(leaf["status"]), parts[1], parts[0]))
    return out


# ── baseline ─────────────────────────────────────────────────────────────────


def _load(rel: str) -> dict[str, Any] | None:
    try:
        data = json.loads((ROOT / rel).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def baseline() -> tuple[dict[str, Any] | None, bool]:
    """(baseline, intact). None = not created or not sealed: I4b is inactive."""
    seal = ROOT / BASELINE_SEAL
    path = ROOT / BASELINE
    if not seal.is_file() or not path.is_file():
        return None, False
    data = _load(BASELINE)
    if data is None:
        return {"selection": {}, "exempt_in_progress": []}, False
    want = seal.read_text(encoding="utf-8").split(maxsplit=1)
    return data, bool(want) and want[0] == _sha_file(path)


def _inactive_note() -> None:
    print(
        "note: I4b inactive: no sealed I4 baseline (progress/oracle_baseline.json) — the "
        "human creates it: python3 harness/_oracle.py baseline-create --from <pre-rule commit>, "
        "Codex reviews it, then python3 harness/_oracle.py baseline-seal"
    )


def _active() -> dict[str, Any] | None:
    data, intact = baseline()
    if data is None:
        _inactive_note()
        return None
    if not intact:
        warn(
            f"the I4 baseline {BASELINE} does not match its seal {BASELINE_SEAL}: it changed "
            "outside the contract flow — fix: restore it from git (git checkout -- "
            f"{BASELINE}) or reseal through contract-approve"
        )
    return data


def _write_baseline(data: dict[str, Any]) -> None:
    path = ROOT / BASELINE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _seal_baseline() -> None:
    (ROOT / BASELINE_SEAL).write_text(
        f"{_sha_file(ROOT / BASELINE)}  {BASELINE}\n", encoding="utf-8"
    )


def baseline_create(args: list[str]) -> int:
    if len(args) != 2 or args[0] != "--from":
        print("usage: _oracle.py baseline-create --from <pre-rule commit>", file=sys.stderr)
        return 2
    commit = _git("rev-parse", "--verify", "-q", f"{args[1]}^{{commit}}")
    if commit is None:
        say("FAIL", f"baseline-create: {args[1]} is not a commit", sys.stderr)
        return 1
    commit = commit.strip()
    inv = inventory()
    for key in sorted(inv):
        rel = key.split("[", 1)[0]
        if key.startswith("plugin:") or not (ROOT / rel).is_file():
            continue
        blob = _git("rev-parse", "-q", "--verify", f"{commit}:{rel}")
        have = _git("hash-object", "--", rel)
        if blob is None or have is None or blob.strip() != have.strip():
            warn(f"baseline-create: {rel} differs from {commit[:12]}: review it before sealing")
    records = _git_path("harness-oracle")
    live = oracles()
    data = {
        "version": 1,
        "from": commit,
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "selection": inv,
        "oracles": {rel: sha for _, status, rel, sha in live if status in ("done", "baseline")},
        "exempt_in_progress": sorted(
            {
                leaf
                for leaf, status, _, _ in live
                if status == "in_progress" and not (records / f"red_{leaf}.json").is_file()
            }
        ),
    }
    _write_baseline(data)
    say("OK", f"wrote {BASELINE} from {commit[:12]}: have Codex review it, then baseline-seal")
    return 0


def baseline_seal(_: list[str]) -> int:
    if _load(BASELINE) is None:
        say("FAIL", f"baseline-seal: no readable {BASELINE}", sys.stderr)
        return 1
    _seal_baseline()
    say("OK", f"sealed {BASELINE} -> {BASELINE_SEAL}: I4b WARN checks are active")
    return 0


# ── execution evidence ───────────────────────────────────────────────────────


def _junit_cases(path: Path) -> dict[str, list[tuple[str, str]]] | None:
    """file -> [(test name, outcome)], outcome passed|failed|error|skipped. A collection
    error is an `error` node named after the module: never a collected, failing test."""
    try:
        tree = ET.parse(path)  # noqa: S314 - the project's own pytest output
    except (OSError, ET.ParseError):
        return None
    cases: dict[str, list[tuple[str, str]]] = {}
    for case in tree.iter("testcase"):
        rel = (case.get("file") or "").replace(os.sep, "/").removeprefix("./")
        outcome = "passed"
        for child in case:
            if child.tag == "failure":
                outcome = "failed"
            elif child.tag == "error" and outcome != "failed":
                outcome = "error"
            elif child.tag == "skipped" and outcome == "passed":
                outcome = "skipped"
        cases.setdefault(rel, []).append((case.get("name") or "?", outcome))
    return cases


def _clog(path: Path) -> dict[str, tuple[str, str]] | None:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    out: dict[str, tuple[str, str]] = {}
    for line in lines:
        parts = line.split("\t")
        if len(parts) == 3:
            out[parts[0].removeprefix("./")] = (parts[1], parts[2])
    return out


def _check_python(rel: str, status: str, cases: dict[str, list[tuple[str, str]]] | None) -> None:
    if cases is None:
        warn(
            f"oracle {rel}: cannot establish that it ran (no pytest junit report from the "
            "check) — fix: let harness/run_check.sh run pytest (no --junitxml in the Makefile)"
        )
        return
    got = [c for f, cs in cases.items() if f and (rel == f or rel.endswith(f"/{f}")) for c in cs]
    ran = [c for c in got if c[1] in ("passed", "failed")]
    if not got or not ran:
        warn(
            f"oracle {rel}: not executed by the normal check (deselected, ignored, all "
            "skipped or a collection error) — fix: restore the test selection "
            "(Makefile test, conftest.py, pytest "
            "config) so it runs"
        )
    if status != "done":
        return
    for name, outcome in got:
        if outcome == "skipped":
            warn(
                f"oracle {rel}::{name} of a done leaf was skipped or xfailed — fix: remove the "
                "skip/xfail (oracles are Codex-owned; report it as a blocker)"
            )
        elif outcome in ("failed", "error"):
            warn(f"oracle {rel}::{name} of a done leaf did not pass — fix: make it pass")


def _check_c(rel: str, status: str, log: dict[str, tuple[str, str]] | None) -> None:
    if log is None:
        warn(
            f"oracle {rel}: cannot establish that it ran (the C adapter wrote no run log) — "
            "fix: add the HARNESS_ORACLE_CLOG line of templates-c/Makefile to the test target"
        )
        return
    entry = log.get(rel)
    if entry is None:
        warn(
            f"oracle {rel}: not executed by the normal check (missing from TESTS) — fix: "
            "keep it in the Makefile's TESTS"
        )
        return
    sha, rc = entry
    target = ROOT / rel
    if not target.is_file() or sha != _sha_file(target):
        warn(
            f"oracle {rel}: the binary that ran was built from a stale source — fix: "
            "rebuild it from the sealed source in the same run (make clean check)"
        )
    elif status == "done" and rc != "0":
        warn(f"oracle {rel} of a done leaf did not pass (exit {rc}) — fix: make it pass")


def _evidence_args(args: list[str]) -> tuple[Path | None, Path | None, set[str]]:
    junit: Path | None = None
    clog: Path | None = None
    expect: set[str] = set()
    it = iter(args)
    for arg in it:
        if arg == "--junit":
            junit = Path(next(it, ""))
        elif arg == "--clog":
            clog = Path(next(it, ""))
        elif arg == "--expect-red":
            expect = {p.strip().removeprefix("./") for p in next(it, "").split(",") if p.strip()}
    return junit, clog, expect


def evidence(args: list[str]) -> int:
    junit, clog, expect = _evidence_args(args)
    base = _active()
    if base is None:
        return 0
    _report_selection(base.get("selection") or {}, inventory(), "the sealed I4 baseline")
    cases = _junit_cases(junit) if junit is not None and junit.is_file() else None
    log = _clog(clog) if clog is not None and clog.is_file() else None
    for _leaf, status, rel, _sha in oracles():
        if rel in expect:
            continue  # the re-gate third run's validated expected-red set
        if not (ROOT / rel).is_file():
            warn(f"oracle {rel}: sealed but missing — fix: restore it (git checkout -- {rel})")
            continue
        if rel.endswith(".py"):
            _check_python(rel, status, cases)
        elif rel.endswith(".c"):
            _check_c(rel, status, log)
        else:
            warn(
                f"oracle {rel}: cannot establish that it ran (no adapter for this file type) "
                "— fix: report it; the harness has no execution adapter for it"
            )
    return 0


def _report_selection(base: Inventory, now: Inventory, against: str) -> None:
    for key in sorted(now):
        if now[key] == "UNRESOLVED":
            warn(
                f"selection input {key}: unresolved (no file found, so its content is not "
                "covered) — fix: reinstall the plugin (uv sync), or name the file literally"
            )
    for key in _selection_changes(base, now):
        state = "added" if key not in base else "removed" if key not in now else "changed"
        warn(f"selection input {key} {state} since {against} — {FIX_CONTRACT}")


# ── red evidence at the plan gate ────────────────────────────────────────────


def _red_path(leaf: str) -> Path:
    return _git_path("harness-oracle") / f"red_{leaf}.json"


def _regated(leaf: str) -> Path:
    return _git_path("harness-oracle") / f"regated_{leaf}"


def red_drop(args: list[str]) -> int:
    """A plan gate started: the old record goes, and a baseline exemption ends."""
    if len(args) == 1:
        _red_path(args[0]).unlink(missing_ok=True)
        _regated(args[0]).parent.mkdir(parents=True, exist_ok=True)
        _regated(args[0]).write_text("", encoding="utf-8")
    return 0


def _pytest_cmd() -> list[str]:
    return shlex.split(os.environ.get("HARNESS_PYTEST_CMD") or "uv run pytest")


def red_record(args: list[str]) -> int:
    if len(args) not in (1, 2):
        return 2
    leaf = args[0]
    check_rc = args[1] if len(args) == 2 else None
    path = _red_path(leaf)
    path.unlink(missing_ok=True)  # a rerun replaces it; never reused
    files = [p.relative_to(ROOT).as_posix() for p in _harness.acceptance_files(ROOT, leaf)]
    record: dict[str, Any] = {
        "leaf": leaf,
        "run_id": uuid.uuid4().hex,
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "check_rc": check_rc,
        "oracles": {rel: _sha_file(ROOT / rel) for rel in files},
        "selection": _inventory_digest(inventory()),
        "collected": [],
        "failing": [],
        "adapter": "pytest",
    }
    py = [rel for rel in files if rel.endswith(".py")]
    if len(py) != len(files):
        record["adapter"] = "unsupported"
        warn(
            f"red evidence of {leaf}: cannot establish a targeted red run for non-Python "
            "oracles — fix: none yet (C red evidence comes with the FAIL issue)"
        )
    if py:
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
        with tempfile.TemporaryDirectory() as tmp:
            junit = Path(tmp) / "red.xml"
            cmd = [
                *_pytest_cmd(),
                "-p",
                "no:cacheprovider",
                f"--rootdir={ROOT}",
                "-o",
                "junit_family=xunit1",
                f"--junitxml={junit}",
                *py,
            ]
            res = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, check=False)
            record["rc"] = res.returncode
            cases = _junit_cases(junit) or {}
        for rel in py:
            for name, outcome in cases.get(rel, []):
                if outcome == "error":
                    record.setdefault("errors", []).append(f"{rel}::{name}")
                    continue
                node = f"{rel}::{name}"
                record["collected"].append(node)
                if outcome == "failed":
                    record["failing"].append(node)
        if not record["collected"] or record["failing"] != record["collected"]:
            warn(
                f"red evidence of {leaf}: the new oracle did not fail before implementation "
                f"({len(record['failing'])}/{len(record['collected'])} collected nodes failed) "
                "— fix: Codex rewrites the oracle so it is red now"
            )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    say("OK", f"red evidence of {leaf}: {len(record['collected'])} node(s) -> {path}")
    return 0


def red_check(args: list[str]) -> int:
    if len(args) != 1:
        return 2
    leaf = args[0]
    base = _active()
    if base is None:
        return 0
    if leaf in (base.get("exempt_in_progress") or []) and not _regated(leaf).exists():
        print(
            f"note: {leaf} is exempt from red evidence in the I4 baseline (until its "
            "next plan gate)"
        )
        return 0
    try:
        rec = json.loads(_red_path(leaf).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rec = None
    if not isinstance(rec, dict):
        warn(
            f"no red evidence for {leaf}: the plan gate did not record its oracle collected "
            f"and failing — fix: ./harness/review_with_codex.sh plan {leaf}"
        )
        return 0
    collected = rec.get("collected") or []
    covered = {str(n).split("::", 1)[0] for n in collected}
    oracle_files = set((rec.get("oracles") or {}).keys())
    if (
        rec.get("adapter") != "pytest"
        or not collected
        or rec.get("failing") != collected
        or rec.get("errors")
        or rec.get("rc") != 1
        or covered != oracle_files
    ):
        warn(
            f"red evidence of {leaf} does not show its oracle collected and failing "
            f"(adapter {rec.get('adapter')}, {len(rec.get('failing') or [])}/{len(collected)} "
            f"failing) — fix: ./harness/review_with_codex.sh plan {leaf}"
        )
    files = [p.relative_to(ROOT).as_posix() for p in _harness.acceptance_files(ROOT, leaf)]
    now = {rel: _sha_file(ROOT / rel) for rel in files}
    if now != rec.get("oracles"):
        warn(
            f"oracle of {leaf} changed since its red record (plan gate) — fix: restore it, "
            f"or re-run ./harness/review_with_codex.sh plan {leaf}"
        )
    if _inventory_digest(inventory()) != rec.get("selection"):
        warn(f"selection inputs changed since the red record of {leaf} — {FIX_CONTRACT}")
    return 0


# ── contract flow ────────────────────────────────────────────────────────────


def _proposal_digest(base: Inventory, now: Inventory) -> str:
    return _sha_bytes(_canon({"from": base, "to": now}).encode())


def contract_propose(_: list[str]) -> int:
    base = _active()
    if base is None:
        return 0
    selection = base.get("selection") or {}
    now = inventory()
    changes = _selection_changes(selection, now)
    if not changes:
        say("OK", "contract: the selection inputs match the baseline; nothing to propose")
        return 0
    digest = _proposal_digest(selection, now)
    data = {"diff": digest, "from": selection, "to": now, "changes": changes}
    (ROOT / PROPOSAL).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", "utf-8")
    say(
        "OK",
        f"contract proposal {digest} ({len(changes)} input(s)) -> {PROPOSAL}: next "
        "./harness/review_with_codex.sh contract",
    )
    return 0


def _review_of(text: str) -> tuple[str, str]:
    verdict = RE_VERDICT.search(text)
    diff = RE_DIFF.search(text)
    return (verdict.group(1) if verdict else "", diff.group(1) if diff else "")


def contract_review(_: list[str]) -> int:
    # The I5 verification contract (issue #66) shares this entry point
    # (review_with_codex.sh contract).
    import _contract

    config = (ROOT / _contract.PROPOSAL).is_file()
    if config:
        _contract.contract_review([])
    prop = _load(PROPOSAL)
    if prop is None and config:
        return 0
    if prop is None:
        warn(f"contract: no {PROPOSAL} — fix: python3 harness/_oracle.py contract-propose")
        return 0
    digest = str(prop.get("diff", ""))
    changed = sorted({k.split("[", 1)[0] for k in prop.get("changes", []) if ":" not in k})
    diff = (_git("diff", "HEAD", "--", *changed) or "") if changed else ""
    prompt = (
        "You review a change to the test selection inputs of a harness project (what the "
        "normal check selects and runs). APPROVE only if no sealed oracle "
        "(tests/acceptance/) can be deselected, skipped, xfailed or weakened by it.\n"
        f"Proposal ({PROPOSAL}, diff hash {digest}):\n{json.dumps(prop, indent=2)}\n"
        f"git diff HEAD of the files:\n{diff}\n"
        "Answer with a line `**Verdict:** APPROVED` or `**Verdict:** CHANGES_REQUESTED` "
        "and your reasons."
    )
    if os.environ.get("HARNESS_CODEX_MODE") == "manual":
        print(prompt)
        print(f"--- write {CONTRACT_REVIEW} with the verdict and the line `diff: {digest}` ---")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "last.md"
        res = subprocess.run(
            ["codex", "exec", "--sandbox", "read-only", "-o", str(out), "-"],
            input=prompt.encode(),
            cwd=ROOT,
            check=False,
        )
        text = out.read_text(encoding="utf-8") if out.is_file() else ""
    verdict = _review_of(text)[0]
    if res.returncode != 0 or verdict not in ("APPROVED", "CHANGES_REQUESTED"):
        warn(
            "contract: the reviewer gave no valid verdict; nothing recorded — fix: run "
            "./harness/review_with_codex.sh contract again"
        )
        return 0
    (ROOT / CONTRACT_REVIEW).write_text(
        f"# Selection contract review\n\n**Verdict:** {verdict}\n\ndiff: {digest}\n\n{text}\n",
        encoding="utf-8",
    )
    say(
        "OK",
        f"contract review {verdict} for {digest}: the human approves with "
        f"python3 harness/_oracle.py contract-approve {digest}",
    )
    return 0


def contract_approve(args: list[str]) -> int:
    if len(args) != 1:
        return 2
    want = args[0]
    base, _ = baseline()
    prop = _load(PROPOSAL)
    review = ROOT / CONTRACT_REVIEW
    problems: list[str] = []
    now = inventory()
    if base is None or prop is None:
        problems.append(f"no sealed baseline or no {PROPOSAL}")
    else:
        frm, to = prop.get("from"), prop.get("to")
        if prop.get("diff") != want or _proposal_digest(frm or {}, to or {}) != want:
            problems.append("the proposal does not hash to this diff (edited after review?)")
        if frm != (base.get("selection") or {}) or to != now:
            problems.append("the selection inputs or the baseline changed after the proposal")
        verdict, digest = _review_of(review.read_text("utf-8") if review.is_file() else "")
        if verdict != "APPROVED" or digest != want:
            problems.append(f"{CONTRACT_REVIEW} does not approve this diff hash")
    if problems or base is None or prop is None:
        for problem in problems:
            warn(
                f"contract-approve {want[:12]}: refused, nothing resealed: {problem} — fix: "
                "python3 harness/_oracle.py contract-propose, then "
                "./harness/review_with_codex.sh contract"
            )
        return 0
    base["selection"] = now
    base.setdefault("contracts", []).append(
        {"diff": want, "approved": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    )
    _write_baseline(base)
    _seal_baseline()
    (ROOT / PROPOSAL).unlink(missing_ok=True)
    say("OK", f"contract {want[:12]} approved: baseline resealed")
    return 0


# ── re-plan (issue #125) ─────────────────────────────────────────────────────

REPLAN_DIR = "harness-replan"  # git-path; harness-owned (.git/harness-*)
RE_LEAF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]*$")
RE_SNAPSHOT = re.compile(r"^[0-9a-f]{16}$")
RE_DIGEST = re.compile(r"^[0-9a-f]{64}$")
ORACLE_DIR = PurePosixPath("tests/acceptance")


def _oracle_manifest(leaf: str) -> Path:
    return ROOT / "progress" / f"acceptance_{leaf}.sha256"


def _is_oracle_rel(leaf: str, rel: str) -> bool:
    """One of the leaf's oracle files as the seal names them: tests/acceptance/test_<leaf>.*
    (exact stem, normalised, relative; issue #130)."""
    path = PurePosixPath(rel)
    return (
        str(path) == rel
        and "\\" not in rel
        and path.parent == ORACLE_DIR
        and path.stem == f"test_{leaf}"
        and path.name.startswith(f"test_{leaf}.")
    )


def _manifest_entries(text: str, leaf: str) -> dict[str, str] | None:
    """The manifest's path -> digest, or None unless every line is `<sha256>  <oracle
    file of leaf>` once (fail closed: a path outside the oracle is never read)."""
    entries: dict[str, str] = {}
    for line in text.splitlines():
        digest, sep, rel = line.partition("  ")
        if not sep or not RE_DIGEST.match(digest) or rel in entries:
            return None
        if not _is_oracle_rel(leaf, rel):
            return None
        entries[rel] = digest
    return entries or None


def _regular(base: Path, rel: str) -> Path | None:
    """base/rel when no component below base is a link and it is a regular file."""
    path = base
    for part in PurePosixPath(rel).parts:
        path = path / part
        if path.is_symlink():
            return None
    return path if path.is_file() else None


def _verified(base: Path, entries: dict[str, str], exact: bool = False) -> bool:
    """Every entry is a regular file under base with its digest; with exact, base holds
    nothing else (no other file, no link)."""
    try:
        if base.is_symlink() or not base.is_dir():
            return False
        for rel, digest in entries.items():
            path = _regular(base, rel)
            if path is None or _sha_file(path) != digest:
                return False
        if not exact:
            return True
        found: set[str] = set()
        for top, dirs, files in os.walk(base):
            for name in (*dirs, *files):
                full = Path(top) / name
                if full.is_symlink():
                    return False
                if name in files:
                    found.add(full.relative_to(base).as_posix())
        return found == set(entries)
    except OSError:
        return False


# Variables that move or narrow git's discovery: the re-plan commands ignore them, so
# the snapshot location is the project's own git dir, as the guard sees it (#130).
GIT_DISCOVERY_VARS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_CEILING_DIRECTORIES",
    "GIT_DISCOVERY_ACROSS_FILESYSTEM",
)


def _project_git_only() -> None:
    for var in GIT_DISCOVERY_VARS:
        os.environ.pop(var, None)


def _read(path: Path) -> str | None:
    try:
        return None if path.is_symlink() else path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _guard_owned(path: Path) -> bool:
    """The guard keeps Claude from writing `path` (resolved), in this worktree."""
    try:
        import _guard

        return _guard.protected_kind(Path(os.path.realpath(path))) == "codex-owned"
    except Exception:  # noqa: BLE001 - any doubt about the guard refuses (fail closed)
        return False


def _sealed_oracle(leaf: str) -> tuple[str, dict[str, str], Path] | str:
    """The leaf's seal text, its entries and the snapshot dir named after it, or why not."""
    text = _read(_oracle_manifest(leaf))
    if text is None:
        return f"no readable progress/acceptance_{leaf}.sha256"
    entries = _manifest_entries(text, leaf)
    if entries is None:
        return f"progress/acceptance_{leaf}.sha256 names files outside its oracle"
    snap = _git_path(REPLAN_DIR) / leaf / _sha_bytes(text.encode("utf-8"))[:16]
    if not _guard_owned(snap):
        return f"{snap} is not protected by the guard, so no copy can be trusted there"
    return text, entries, snap


def replan_snapshot(args: list[str]) -> int:
    """The sealed oracle of <leaf>, verified: built from the working files when they
    still match the seal, else an earlier round's copy of this same seal (a rejected
    round may have rewritten the files). Printed: the snapshot directory, holding
    manifest.sha256 and oracle/<path>. Exit 1 when no verified copy exists."""
    if len(args) != 1 or not RE_LEAF.match(args[0]):
        print(__doc__, file=sys.stderr)
        return 2
    _project_git_only()
    leaf = args[0]
    sealed = _sealed_oracle(leaf)
    if isinstance(sealed, str):
        say("FAIL", f"re-plan of {leaf}: {sealed}; the re-plan was not run")
        return 1
    text, entries, snap = sealed
    if not _verified(snap / "oracle", entries, exact=True):
        if not _verified(ROOT, entries):
            say(
                "FAIL",
                f"re-plan of {leaf}: its oracle differs from its seal and no verified copy of "
                "the sealed oracle exists, so the reviewer could not see what it replaces. "
                "The human restores the sealed tests (git) or decides; the re-plan was not run",
            )
            return 1
        try:
            shutil.rmtree(snap, ignore_errors=True)
            for rel in entries:
                (snap / "oracle" / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / rel, snap / "oracle" / rel)
            (snap / "manifest.sha256").write_text(text, encoding="utf-8")
        except OSError as exc:
            say("FAIL", f"re-plan of {leaf}: could not copy the sealed oracle: {exc}")
            return 1
    print(snap)
    return 0


def _snapshot_of(leaf: str, raw: str) -> tuple[Path, dict[str, str]] | str:
    """The harness's own re-plan snapshot of <leaf> that <raw> names (and its entries),
    or why not (issue #130). Location: git-path harness-replan/<leaf>/<16 hex>, no link
    on the way. Ownership: the guard keeps Claude from writing it, in every worktree.
    Content: named after its manifest's hash, and exactly the manifest's oracle files,
    each a regular file with its digest."""
    base = _git_path(REPLAN_DIR)
    real = Path(os.path.realpath(raw))
    folder = base / leaf / real.name
    if not RE_SNAPSHOT.match(real.name) or real != Path(os.path.realpath(folder)):
        return f"{raw} is not a re-plan snapshot of {leaf} made by the harness"
    if any(p.is_symlink() for p in (base, base / leaf, folder)) or not _guard_owned(real):
        return f"{raw} is not harness-owned (a link on its path, or Claude could write it)"
    text = _read(folder / "manifest.sha256")
    named = text is not None and _sha_bytes(text.encode("utf-8"))[:16] == real.name
    entries = _manifest_entries(text, leaf) if text is not None and named else None
    if entries is None or not _verified(folder / "oracle", entries, exact=True):
        return (
            f"{raw} does not match the manifest it is named after, or that manifest names "
            f"files outside the oracle of {leaf}"
        )
    return folder, entries


def _replan_inputs(leaf: str, raw: str) -> tuple[Path, dict[str, str], dict[str, str]] | str:
    """(snapshot, old entries, new entries) for the history, or why it is refused."""
    if _harness.read_verdict(ROOT / f"progress/plan_review_{leaf}.md") != "PLAN_APPROVED":
        return f"{leaf} is not PLAN_APPROVED"
    found = _snapshot_of(leaf, raw)
    if isinstance(found, str):
        return found
    snap, old = found
    text = _read(_oracle_manifest(leaf))
    new = _manifest_entries(text, leaf) if text is not None else None
    if new is None:
        return f"progress/acceptance_{leaf}.sha256 is unreadable or names files outside its oracle"
    if not _verified(ROOT, new):
        return f"the oracle of {leaf} differs from its seal"
    return snap, old, new


def _contents(base: Path, rels: Iterable[str]) -> dict[str, bytes]:
    return {rel: (base / rel).read_bytes() for rel in rels}


def _oracle_diff(old: dict[str, bytes], new: dict[str, bytes]) -> str:
    """The diff of exactly these bytes: it reads no file."""
    lines: list[str] = []
    for rel in sorted(old.keys() | new.keys()):
        before = old.get(rel, b"").decode("utf-8")
        after = new.get(rel, b"").decode("utf-8")
        lines += difflib.unified_diff(
            before.splitlines(keepends=True), after.splitlines(keepends=True),
            f"a/{rel}" if rel in old else "/dev/null",
            f"b/{rel}" if rel in new else "/dev/null",
        )  # fmt: skip
    return "".join(line if line.endswith("\n") else line + "\n" for line in lines)


def replan_history(args: list[str]) -> int:
    """Append the diff old -> new oracle (exact path sets of both manifests) to
    progress/review_history/<leaf>.md, then drop the snapshot used. Only the harness's
    verified snapshot of <leaf> is read, and only once the new oracle is approved and
    matches its seal; a refusal writes nothing and drops nothing (issue #130)."""
    if len(args) != 2 or not RE_LEAF.match(args[0]):
        print(__doc__, file=sys.stderr)
        return 2
    _project_git_only()
    leaf = args[0]
    inputs = _replan_inputs(leaf, args[1])
    if isinstance(inputs, str):
        say(
            "FAIL",
            f"replan-history {leaf}: refused, nothing written or removed: {inputs}. Pass the "
            "snapshot the plan gate printed; if none is left, the human decides",
        )
        return 1
    snap, old, new = inputs
    if old == new:
        say("OK", f"re-plan of {leaf}: the snapshot is its current oracle, nothing superseded")
    else:
        try:
            body = _oracle_diff(_contents(snap / "oracle", old), _contents(ROOT, new))
            history = ROOT / "progress" / "review_history" / f"{leaf}.md"
            history.parent.mkdir(parents=True, exist_ok=True)
            with history.open("a", encoding="utf-8") as fh:
                fh.write(f"\n## Superseded oracle (re-plan, issue #125)\n\n```diff\n{body}```\n")
        except (OSError, UnicodeDecodeError) as exc:
            say("FAIL", f"re-plan of {leaf}: could not record the superseded oracle: {exc}")
            return 1
    shutil.rmtree(snap, ignore_errors=True)
    if not refused_dir(leaf).is_symlink():
        shutil.rmtree(refused_dir(leaf), ignore_errors=True)
    return 0


def replan_drift(args: list[str]) -> int:
    """Exit 0 when the leaf's oracle no longer matches its seal (an earlier round of its
    re-plan rewrote it), 1 when it matches, 2 when the seal is unreadable or names files
    outside the oracle (no drift is assumed: the gate then runs no counterfactual run)."""
    if len(args) != 1 or not RE_LEAF.match(args[0]):
        print(__doc__, file=sys.stderr)
        return 2
    text = _read(_oracle_manifest(args[0]))
    entries = _manifest_entries(text, args[0]) if text is not None else None
    if entries is None:
        say("FAIL", f"replan-drift {args[0]}: no readable seal of its oracle alone")
        return 2
    current = {f.relative_to(ROOT).as_posix() for f in _harness.acceptance_files(ROOT, args[0])}
    return 1 if current == set(entries) and _verified(ROOT, entries) else 0


def replan_digest(args: list[str]) -> int:
    """Print one digest of the leaf's current oracle files (paths and bytes): the gate
    binds a green run to the oracle it checked."""
    if len(args) != 1 or not RE_LEAF.match(args[0]):
        print(__doc__, file=sys.stderr)
        return 2
    rels = [f.relative_to(ROOT).as_posix() for f in _harness.acceptance_files(ROOT, args[0])]
    # A link anywhere below the root marks the file: the same bytes through a link are
    # not the file the run checked.
    files = {
        rel: _sha_file(path) if (path := _regular(ROOT, rel)) else "not-a-regular-file"
        for rel in rels
    }
    print(_files_digest(files))
    return 0


def _files_digest(files: dict[str, str]) -> str:
    return _sha_bytes("".join(f"{sha}  {rel}\n" for rel, sha in files.items()).encode("utf-8"))


# ── what a rejected re-plan left (fly-in 3.4.5) ──────────────────────────────

# In the snapshot of the seal that round started from, next to its verified copy: guard-owned,
# and dropped with it once an approval re-seals the oracle.
REJECTED_RECORD = "rejected.json"


def _current_oracle(leaf: str) -> dict[str, bytes] | None:
    """path -> bytes of the leaf's oracle files now, each read once; None when one is not a
    regular file reached without links, or there is none."""
    rels = [p.relative_to(ROOT).as_posix() for p in _harness.acceptance_files(ROOT, leaf)]
    paths = {rel: _regular(ROOT, rel) for rel in rels}
    found = {rel: path.read_bytes() for rel, path in paths.items() if path is not None}
    return found if found and len(found) == len(rels) else None


def _rejection(leaf: str) -> str | None:
    """The digest of the leaf's plan verdict when it is a CHANGES_REQUESTED with its
    receipt, else None."""
    rel = f"progress/plan_review_{leaf}.md"
    path = _regular(ROOT, rel)
    if path is None or _harness.read_verdict(path) != _verdict.REJECTED:
        return None
    receipt = ROOT / _verdict.receipt_rel(rel)
    return _sha_file(path) if _verdict._receipt_matches(ROOT, receipt, rel, "plan") else None


def refused_approval(leaf: str) -> bool:
    """The rejection on disk is an approval that the harness refused for its list of checks."""
    text = _read(ROOT / f"progress/plan_review_{leaf}.md")
    return text is not None and _rejection(leaf) is not None and _verdict.is_listless(text)


def refused_dir(leaf: str) -> Path:
    return _git_path(REPLAN_DIR) / leaf / "refused"


def keep_refused(leaf: str, files: dict[str, bytes]) -> None:
    """Keep what a refused approval left, before the sealed version takes its place."""
    digest = _files_digest({rel: _sha_bytes(data) for rel, data in files.items()})
    folder = refused_dir(leaf) / _sha_bytes(digest.encode("utf-8"))[:16]
    if folder.parent.is_symlink() or folder.is_symlink() or not _guard_owned(folder):
        raise OSError(f"{folder} is not protected by the guard")
    shutil.rmtree(folder, ignore_errors=True)
    for rel, data in files.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_bytes(data)


def _put_back(leaf: str, state: _ReplanState) -> str:
    """After a refused approval, the next round starts from the sealed oracle: a drifted one
    would ask for a green run, which a changed test configuration does not let happen. Returns
    why it could not be done, or ""."""
    try:
        keep_refused(leaf, state.current)
        for rel in state.sealed:
            (ROOT / rel).parent.mkdir(parents=True, exist_ok=True)
            _verdict.put_atomic(
                _verdict.OsFileSystem(), ROOT / rel,
                (state.snap / "oracle" / rel).read_bytes(), os.getpid(),
            )  # fmt: skip
        for rel in state.current.keys() - state.sealed.keys():
            (ROOT / rel).unlink()
    except OSError as exc:
        return f"the sealed oracle could not be put back: {exc}"
    return ""


class _ReplanState(NamedTuple):
    """One moment of a rejected re-plan; everything said about its oracle comes from
    `current`, one read of the files (a second one could find other bytes)."""

    snap: Path  # the snapshot of the current seal
    sealed: dict[str, str]  # its entries
    verdict: str  # digest of the rejected verdict
    current: dict[str, bytes]

    @property
    def oracle(self) -> dict[str, str]:
        return {rel: _sha_bytes(data) for rel, data in self.current.items()}

    def record(self) -> dict[str, object]:
        return {"verdict": self.verdict, "oracle": self.oracle}


def _replan_state(leaf: str) -> _ReplanState | str:
    """The state of the leaf's rejected re-plan now, or why the oracle in the tree cannot
    be its work."""
    sealed = _sealed_oracle(leaf)
    if isinstance(sealed, str):
        return sealed
    found = _snapshot_of(leaf, str(sealed[2]))
    if isinstance(found, str):
        return found
    verdict = _rejection(leaf)
    if verdict is None:
        return f"progress/plan_review_{leaf}.md is not a CHANGES_REQUESTED with its receipt"
    current = _current_oracle(leaf)
    if current is None:
        return f"the oracle of {leaf} is missing or reached through a link"
    return _ReplanState(found[0], found[1], verdict, current)


def _read_json(path: Path) -> object:
    text = _read(path)
    try:
        return None if text is None else json.loads(text)
    except ValueError:
        return None


def rejected_rewrite(leaf: str) -> bool | None:
    """Whether the oracle of <leaf>, byte for byte what the last, rejected round of its
    re-plan left, differs from its seal; None when it is not that (no record, another
    verdict or seal, any other change: fail closed)."""
    _project_git_only()
    state = _replan_state(leaf) if RE_LEAF.match(leaf) else "not a subtask"
    if isinstance(state, str):
        return None
    if _read_json(state.snap / REJECTED_RECORD) != state.record():
        return None
    return state.oracle != state.sealed


def replan_record(args: list[str]) -> int:
    """Record the oracle a rejected round of the re-plan left (the sealed one, put back here,
    after an approval that the harness refused for its list of checks). The gate calls it with the
    digest of the oracle right after its verdict is final; a human (manual mode, or a round
    of an older toolkit) reads the change first and then confirms its digest."""
    if len(args) not in (1, 2) or not RE_LEAF.match(args[0]):
        print(__doc__, file=sys.stderr)
        return 2
    _project_git_only()
    leaf = args[0]
    state = _replan_state(leaf)
    if isinstance(state, str):
        say("FAIL", f"replan-record {leaf}: nothing recorded: {state}")
        return 1
    digest = _files_digest(state.oracle)
    if len(args) == 1:
        print(_oracle_diff(_contents(state.snap / "oracle", state.sealed), state.current), end="")
        print(
            f"Nothing recorded yet. This is what differs from the sealed oracle of {leaf}. If its\n"
            "last plan gate, which requested changes, wrote all of it, confirm it:\n"
            f"  python3 harness/_oracle.py replan-record {leaf} {digest}"
        )
        return 1
    if args[1] != digest or _current_oracle(leaf) != state.current:
        say("FAIL", f"replan-record {leaf}: nothing recorded: the oracle is not {args[1]}")
        return 1
    if refused_approval(leaf) and state.oracle != state.sealed:
        problem = _put_back(leaf, state)
        state = problem or _replan_state(leaf)
        if isinstance(state, str):
            say("FAIL", f"replan-record {leaf}: nothing recorded: {state}")
            return 1
        say("OK", f"the sealed oracle of {leaf} is back; the refused one is in {refused_dir(leaf)}")
    _verdict.put_atomic(
        _verdict.OsFileSystem(), state.snap / REJECTED_RECORD,
        (json.dumps(state.record(), indent=2, sort_keys=True) + "\n").encode(), os.getpid(),
    )  # fmt: skip
    say("OK", f"recorded the oracle that the rejected plan gate of {leaf} left")
    return 0


RE_ORACLE_CHANGES = re.compile(r"^##\s+Oracle changes\b")
RE_HEADING = re.compile(r"^#{1,2}\s")
# An entry of `## Oracle changes`: `- <what changed>: <cause> → <why>`; only its lead
# (up to the first colon followed by a space) names what it accounts for, qualified
# names (`TestA.test_x`, `file.py::test_x`) included.
RE_ENTRY = re.compile(r"^\s*[-*]\s+(?P<lead>.+?):\s+\S")
UNNAMED = "<module>"


def _oracle_changes(text: str) -> str:
    """The leads of the entries of the verdict's `## Oracle changes` section, one per
    line ("" when there is none)."""
    leads: list[str] = []
    inside = fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif fenced:
            continue  # an example in a code block is not an entry
        elif RE_ORACLE_CHANGES.match(line):
            inside = True
        elif inside and RE_HEADING.match(line):
            break
        elif inside and (entry := RE_ENTRY.match(line)):
            leads.append(entry["lead"])
    return "\n".join(leads)


DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _bound_names(node: ast.stmt) -> list[str]:
    """The names a top-level statement binds; for a compound statement (if, try, with...)
    every definition inside it; none for an expression."""
    if isinstance(node, DEFS):
        return [node.name]
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return [a.asname or a.name.split(".")[0] for a in node.names]
    targets: list[ast.expr] = []
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
        targets = [node.target]
    else:
        return sorted({n.name for n in ast.walk(node) if isinstance(n, DEFS)})
    return [n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)]


def _members(node: ast.stmt) -> list[tuple[str, str]]:
    """A test class (pytest) splits into its header (name, bases, decorators, any
    non-method statement) and one entry per method, so a changed method is named."""
    if not isinstance(node, ast.ClassDef):
        return [(name, ast.dump(node)) for name in _bound_names(node) or [UNNAMED]]
    methods = [m for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
    rest = [m for m in node.body if m not in methods]
    header = ast.ClassDef(
        name=node.name, bases=node.bases, keywords=node.keywords, body=rest,
        decorator_list=node.decorator_list, type_params=getattr(node, "type_params", []),
    )  # fmt: skip
    return [(node.name, ast.dump(header)), *((m.name, ast.dump(m)) for m in methods)]


Statements = list[tuple[str, str]]


def _statements(data: bytes | None) -> Statements | None:
    """The top-level statements in order, as (bound name, AST dump): formatting never
    shows. None when the source does not parse; an absent file is an empty module."""
    if data is None:
        return []
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError):
        return None
    return [member for node in tree.body for member in _members(node)]


def _grouped(stmts: Statements) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for name, dump in stmts:
        out.setdefault(name, []).append(dump)
    return out


def _python_changes(old: Statements, new: Statements) -> set[str]:
    """Each name whose statements changed, were added or removed, and each name of an
    unchanged statement that moved relative to the others (an assignment moved across
    a definition changes what the definition reads)."""
    before, after = _grouped(old), _grouped(new)
    changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
    rest_old = [s for s in old if s[0] not in changed]
    rest_new = [s for s in new if s[0] not in changed]
    if rest_old != rest_new:
        changed |= {a[0] for a, b in zip(rest_old, rest_new, strict=True) if a != b}
    return changed


def _changed_names(rel: str, before: bytes | None, after: bytes | None) -> list[str]:
    """What the verdict must name for one oracle file: each top-level test, helper,
    constant or import whose code changed, moved, was added or removed (the file's name
    for other module-level code). A file that is not Python, or does not parse, falls
    back to the file's name and every test_* name in either version (fail closed)."""
    if before == after:
        return []
    name = PurePosixPath(rel).name
    old = _statements(before) if rel.endswith(".py") else None
    new = _statements(after) if rel.endswith(".py") else None
    if old is None or new is None:
        text = (before or b"").decode("utf-8", "replace") + "\n"
        text += (after or b"").decode("utf-8", "replace")
        return sorted({name, *re.findall(r"\btest_\w+", text)})
    return sorted(name if k == UNNAMED else k for k in _python_changes(old, new))


def _named(name: str, leads: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", leads) is not None


def _file_bytes(path: Path) -> bytes | None:
    """The file's bytes; None when it is absent. An unreadable file raises (the caller
    fails closed)."""
    return path.read_bytes() if path.is_file() else None


def _unaccounted(leaf: str, snap: Path, old: dict[str, str], leads: str) -> list[str]:
    new = {p.relative_to(ROOT).as_posix() for p in _harness.acceptance_files(ROOT, leaf)}
    missing: list[str] = []
    for rel in sorted(old.keys() | new):
        before = _file_bytes(snap / "oracle" / rel) if rel in old else None
        after = _file_bytes(ROOT / rel) if rel in new else None
        missing += [f"{rel}: {n}" for n in _changed_names(rel, before, after)
                    if not _named(n, leads)]  # fmt: skip
    return missing


def _own_leads(leaf: str, leads: str) -> str:
    """The leads that can account for the leaf's own oracle: not one that names only a
    migrated oracle, whose tests often share their names (fly-in 2.7.3)."""
    item = next((x for x in _harness.leaves() if str(x["id"]) == leaf), {})
    migrated = [PurePosixPath(str(rel)).name for rel in item.get("migrates") or []]
    return "\n".join(
        lead
        for lead in leads.splitlines()
        if f"test_{leaf}." in lead or not any(_named(name, lead) for name in migrated)
    )


def _accounting(leaf: str, snap: Path, old: dict[str, str], leads: str) -> list[str] | str:
    """The unaccounted changes, or why they cannot be computed."""
    try:
        return _unaccounted(leaf, snap, old, leads)
    except OSError as exc:
        return f"an oracle file cannot be read: {exc}"


def replan_accounted(args: list[str]) -> int:
    """A re-plan's PLAN_APPROVED stands only when its `## Oracle changes` names every
    test (and helper, constant or import) of the oracle that differs from the harness's
    verified copy of the sealed oracle; formatting alone never counts (AST compare).
    Exit 0 for any other verdict. Exit 1 lists what is not accounted for, or why the
    copy is refused (fail closed: the gate then refuses the approval)."""
    if len(args) != 3 or not RE_LEAF.match(args[0]):
        print(__doc__, file=sys.stderr)
        return 2
    _project_git_only()
    leaf, raw, verdict = args
    text = _read(ROOT / verdict)
    if text is None:
        say("FAIL", f"replan-accounted {leaf}: {verdict} is missing or not UTF-8 text")
        return 1
    if _harness.read_verdict(ROOT / verdict) != "PLAN_APPROVED":
        return 0
    found = _snapshot_of(leaf, raw)
    if isinstance(found, str):
        say("FAIL", f"replan-accounted {leaf}: refused: {found}")
        return 1
    snap, old = found
    missing = _accounting(leaf, snap, old, _own_leads(leaf, _oracle_changes(text)))
    if isinstance(missing, str):
        say("FAIL", f"replan-accounted {leaf}: refused: {missing}")
        return 1
    for item in missing:
        say(
            "FAIL",
            f"re-plan of {leaf}: {item} differs from the sealed oracle and is not named in "
            f"the `## Oracle changes` section of {verdict}",
        )
    if not missing:
        say("OK", f"re-plan of {leaf}: every oracle change is accounted for")
    return 1 if missing else 0


COMMANDS = {
    "evidence": evidence,
    "inventory": lambda _: print(json.dumps(inventory(), indent=2, sort_keys=True)) or 0,
    "baseline-create": baseline_create,
    "baseline-seal": baseline_seal,
    "red-record": red_record,
    "red-drop": red_drop,
    "red-check": red_check,
    "contract-propose": contract_propose,
    "contract-review": contract_review,
    "contract-approve": contract_approve,
    "replan-snapshot": replan_snapshot,
    "replan-history": replan_history,
    "replan-drift": replan_drift,
    "replan-accounted": replan_accounted,
    "replan-digest": replan_digest,
    "replan-record": replan_record,
}

# They decide or change what is sealed for every line: closed during a parallel pair (C8).
RESEALING = ("baseline-create", "baseline-seal", "contract-review", "contract-approve")


def main(argv: list[str]) -> int:
    os.chdir(ROOT)
    cmd, *rest = argv or [""]
    command = COMMANDS.get(cmd)
    if command is None:
        print(__doc__, file=sys.stderr)
        return 2
    problems = _parallel_lock.gate_problems(cmd) if cmd in RESEALING else []
    for problem in problems:
        say("FAIL", problem)
    return 1 if problems else int(command(rest))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
