#!/usr/bin/env python3
"""One-time migration of an installed project to the shared, symlinked files.

Projects installed before lib/harness.mk and lib/WORKFLOW.md existed have the
harness targets copied into their Makefile and the workflow rules copied into
their CLAUDE.md, so later harness changes never reached them. After this
migration they reach every project through the harness/ symlink.

Usage: python3 _upgrade.py migrate <project> [--apply [--yes]]
       python3 _upgrade.py rollback <project> <migration> [--apply [--yes]]
       python3 _upgrade.py link <project>
       python3 _upgrade.py migrate-links <project> [--apply [--yes]]
       python3 _upgrade.py sync-workflow <project>
       python3 _upgrade.py local-entries | unshared | allow-reading <project>
       (install.sh <project> --migrate | --rollback <migration> [--apply] [--yes]
        | --link | --migrate-links [--apply] [--yes])

Without --apply it is a dry-run: it prints the diff and writes nothing. It never
creates, deletes or retargets a link: the expected links must already exist. An
applied migration backs up every file under .harness/migrations/<id>/ and writes
all files or none; --rollback <id> restores them and deletes the ones it created.
--apply and --yes are for the human (Claude never runs them).

Makefile: each harness-owned target (see harness.mk) defined in the project
Makefile is removed when its recipe is identical to harness.mk's; any customised
one stops the migration with nothing changed (move the custom part into a
project target and re-run). Then the guard + `include harness/harness.mk` go at
the end, and `make -pn` must show every harness target coming from harness.mk
and every other target from the project Makefile, or the Makefile is restored.
CLAUDE.md gains `@.harness/WORKFLOW.md` (in place of `@harness/WORKFLOW.md`, which
Claude Code does not load: issue #137), AGENTS.md a pointer to the rules, and
docs/plan/issues/README.md turns the issues lane on; nothing else
of the project is touched. Running it again changes nothing.

Workflow copy (lib/_workflow.py): a CLAUDE.md with that import needs .harness/WORKFLOW.md,
a real copy of the toolkit's, one per clone and out of git. `sync-workflow` makes it equal
(the SessionStart hook, workflow_sync.sh); so do install.sh, --link and --migrate --apply.
It writes nothing in a project whose CLAUDE.md does not import it.

Links (portable across machines and logins): the five harness links are versioned
RELATIVE to one machine-local anchor, .harness/toolkit -> <toolkit> (ignored by
git), e.g. `harness -> .harness/toolkit/lib`. `link` (install.sh --link, make
harness-link) creates what a clone lacks on this machine: the anchor, and any link
git does not track, each kept out of git (.gitignore or info/exclude) so the tree
stays clean; a tracked link is never rewritten there. `migrate-links` moves a
project whose links were versioned with one machine's absolute paths to the
relative shape: a dry-run unless --apply (human-only; --yes skips the question);
the human then commits it, and every other clone runs `make harness-link` once.

A project that chooses packs (harness.toml [standards]) has one link per skill in a real
.claude/skills/ and a notice per pack in .claude/rules/ (lib/_skill_links.py). `link` makes
them, and removes those the selection no longer asks for, in git or out of it like the
other links of the project; --installer only creates. An existing single link is not
converted here: the human does it with lib/_migrate_skills.py. For install.sh,
`local-entries` prints what it keeps out of git, and `unshared` which of them an ignore
rule left out of the root commit, or still shows.
"""

from __future__ import annotations

import contextlib
import difflib
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _changelog
import _config
import _read_rules
import _skill_links
import _templates
import _workflow
from _status import say

TOOLKIT = Path(__file__).resolve().parents[1]
HARNESS_MK = TOOLKIT / "lib" / "harness.mk"
# Links install.sh creates: link path -> toolkit entry. Versioned relative to ANCHOR (see
# link_target()); the migration only verifies them. With chosen packs, project_links()
# has one per skill in place of .claude/skills.
LINKS = {
    ".claude/agents": "agents",
    ".claude/codex": "codex",
    ".claude/skills": "skills",
    ".claude/settings.json": "settings.json",
    "harness": "lib",
}
# The one machine-local entry: this clone's link to this machine's toolkit.
ANCHOR = _skill_links.ANCHOR
RECORD = Path(".harness/templates.json")
MIGRATIONS = Path(".harness/migrations")
MIGRATION_LEVEL_RECORDED = 0  # level a migration by this toolkit leaves the project at
# Raised only by the FAIL-promotion PR of a rule that needs a migration (plan 0.7).
REQUIRED_MIGRATION_LEVEL = 0
ALLOWED = {"Makefile", "CLAUDE.md", "AGENTS.md", "docs/plan/issues/README.md"}
# docs/plan/issues/ turns the issues lane on (make status asks GitHub for the queue).
ISSUES_README = Path(__file__).resolve().parents[1] / "templates/docs/plan/issues/README.md"
ISSUES_DIR = Path("docs/plan/issues/README.md")
INCLUDE = "include harness/harness.mk"
# Where harness/ is missing (a CI checkout, a new machine) only the harness targets
# fail; the project's own targets still run (an $(error) here would stop them all).
GUARD = (
    "\n# Harness targets, shared by every project (keep this block last). harness/ is a\n"
    "# link to this machine's toolkit: where it is not linked (a CI checkout, a new clone\n"
    "# or machine) only these targets fail, the project's own targets above still run,\n"
    "# and `make harness-link` links this clone (HARNESS_HOME: where the toolkit lives).\n"
    "ifneq ($(wildcard harness/harness.mk),)\n"
    f"{INCLUDE}\n"
    "else\n"
    "HARNESS_HOME ?= $(HOME)/.claude-codex-harness\n"
    ".PHONY: plan status check issue issue-start issue-new harness-link\n"
    "plan status check issue issue-start issue-new:\n"
    '\t@echo "harness/ is not linked on this machine: run make harness-link'
    ' (toolkit: $(HARNESS_HOME); elsewhere: make harness-link HARNESS_HOME=<toolkit>)"'
    " >&2; exit 1\n"
    "harness-link:\n"
    '\t@if [ -n "$${CLAUDECODE:-}$${CLAUDE_CODE_ENTRYPOINT:-}$${CODEX_SANDBOX:-}'
    "$${CODEX_SANDBOX_NETWORK_DISABLED:-}$${CODEX_SESSION_ID:-}$${CODEX_THREAD_ID:-}"
    '" ]; then echo "make harness-link is the human\'s:'
    ' refused inside an agent session" >&2; exit 1; fi\n'
    '\t@[ -f "$(HARNESS_HOME)/install.sh" ] || { echo "no harness toolkit at $(HARNESS_HOME):'
    ' clone it there, or run make harness-link HARNESS_HOME=<toolkit>" >&2; exit 1; }\n'
    '\t@bash "$(HARNESS_HOME)/install.sh" "$(CURDIR)" --link\n'
    "endif\n"
)
# The third shape: its harness-link did not know a Codex session without a sandbox.
GUARD_V3 = GUARD.replace("$${CODEX_SESSION_ID:-}$${CODEX_THREAD_ID:-}", "")
# The second shape: its fallback named no command that links a clone.
GUARD_V2 = (
    "\n# Harness targets, shared by every project (keep this block last). harness/ is a\n"
    "# per-machine symlink: where it is missing (a CI checkout, a new machine) only these\n"
    "# targets fail; the project's own targets above still run.\n"
    "ifneq ($(wildcard harness/harness.mk),)\n"
    f"{INCLUDE}\n"
    "else\n"
    ".PHONY: plan status check issue issue-start issue-new\n"
    "plan status check issue issue-start issue-new:\n"
    '\t@echo "harness/ is missing on this machine: run install.sh <project> first" >&2; exit 1\n'
    "endif\n"
)
# The first shape of that block: it stopped every target, so it is replaced.
LEGACY_GUARD = (
    "\n# Harness targets, shared by every project (keep this block last).\n"
    "ifeq ($(wildcard harness/harness.mk),)\n"
    "$(error harness/ is missing on this machine: run install.sh <project> first)\n"
    "endif\n"
    f"{INCLUDE}\n"
)
LEGACY_GUARDS = (GUARD_V3, GUARD_V2, LEGACY_GUARD)
POINTER = (
    "\n> Shared workflow, the same in every project (leader role, gates, issues lane):\n"
    "> `harness/WORKFLOW.md`.\n"
)
# Scoped lint (#92): the exact pre-#92 template recipe is upgraded; a customised
# lint is the project's and is left alone (lint_note() tells how to scope it).
LEGACY_LINT = "lint:\n\tuv run ruff check .\n\tuv run ruff format --check .\n"
LINT = (
    "# Scoped lint (#76): the post-write hook runs `make lint LINT_FILES=<written file>`\n"
    "# for files with a LINT_EXTS extension; plain `make lint` checks the whole project.\n"
    "LINT_FILES ?= .\n"
    "LINT_EXTS := .py .pyi\n"
    "\n"
    "lint:\n"
    "\tuv run ruff check -- $(LINT_FILES)\n"
    "\tuv run ruff format --check -- $(LINT_FILES)\n"
)
RE_LINT_FILES = re.compile(r"^[ \t]*LINT_FILES[ \t]*[?:+]?=", re.MULTILINE)
RE_LINT_VARS = re.compile(r"^[ \t]*(?:override[ \t]+)?LINT_(?:FILES|EXTS)\b", re.MULTILINE)
RE_RULE = re.compile(r"^([A-Za-z0-9_.-]+)\s*:(?!=)")


class MigrationError(Exception):
    """Refused: nothing was changed."""


def _blocks(lines: list[str]) -> dict[str, list[tuple[int, int, int]]]:
    """target -> every (first comment line, rule line, end) of its rules, in order.

    A target may have several rules (make keeps the last recipe and warns): all of
    them count, so a customised earlier one is never missed."""
    found: dict[str, list[tuple[int, int, int]]] = {}
    for i, line in enumerate(lines):
        m = RE_RULE.match(line)
        if not m or line.startswith(".") or "%" in m.group(1):
            continue
        end = i + 1
        while end < len(lines) and lines[end].startswith("\t"):
            end += 1
        first = i
        while first > 0 and lines[first - 1].startswith("#"):
            first -= 1
        found.setdefault(m.group(1), []).append((first, i, end))
    return found


def _norm(line: str) -> str:
    """Trailing blanks are ignored, except after a backslash: there they end the
    line continuation, so they change the recipe."""
    stripped = line.rstrip()
    return line if stripped.endswith("\\") and stripped != line else stripped


def _recipe(lines: list[str], block: tuple[int, int, int]) -> list[str]:
    return [_norm(line) for line in lines[block[1] : block[2]]]


# Earlier harness.mk recipes, still recognised (exactly) as not customised: a
# project Makefile copied before a change must migrate after it.
LEGACY_RECIPES: dict[str, tuple[tuple[str, ...], ...]] = {
    # Before the per-repo flock (issue #52).
    "check": (
        (
            "check:",
            "\t@rc=0; \\",
            "\t$(MAKE) --no-print-directory -k verify || rc=1; \\",
            "\t./harness/check.sh || rc=1; \\",
            "\texit $$rc",
        ),
    ),
    # Before STATUS_FLAGS (plan Areas, #154), and with it (until make status-area /
    # status-json replaced it): every recipe a copied Makefile may still hold.
    "status": (
        (
            "status:",
            "\t@python3 harness/plan_status.py",
        ),
        (
            "status:",
            "\t@python3 harness/plan_status.py $(STATUS_FLAGS)",
        ),
    ),
}


def _is_shared(name: str, recipe: list[str], current: list[str]) -> bool:
    return recipe == current or tuple(recipe) in LEGACY_RECIPES.get(name, ())


def _harness_recipes() -> dict[str, list[str]]:
    lines = HARNESS_MK.read_text("utf-8").splitlines()
    return {name: _recipe(lines, bs[-1]) for name, bs in _blocks(lines).items()}


def _upgraded_lint(text: str) -> str:
    """`text` with the pre-#92 lint recipe replaced by LINT, only when it is the
    single lint rule, exactly as shipped, and no lint variable is declared."""
    lines = text.splitlines(True)
    rules = _blocks([line.rstrip("\n") for line in lines]).get("lint", [])
    if len(rules) != 1 or RE_LINT_VARS.search(text):
        return text
    _, start, end = rules[0]
    if "".join(lines[start:end]) != LEGACY_LINT:
        return text
    return "".join(lines[:start]) + LINT + "".join(lines[end:])


def lint_note(text: str) -> str | None:
    """Why a Python-set Makefile keeps the full post-write lint, or None."""
    lines = text.splitlines()
    rules = _blocks(lines).get("lint", [])
    if not rules:
        return None
    scoped = RE_LINT_FILES.search(text) and any(
        "$(LINT_FILES)" in line for line in _recipe(lines, rules[-1])
    )
    if scoped:
        return None
    return (
        "Makefile: lint recipe customised, left as is; the post-write hook lints the "
        "whole project (declare LINT_FILES ?= . and use $(LINT_FILES) in lint to scope it)"
    )


def migrated_makefile(text: str, python_lint: bool = False) -> str | None:
    """The migrated Makefile text, or None when it is already migrated. Raises.

    python_lint: the project uses the Python template set (scoped lint, #92)."""
    original = text
    if python_lint:
        text = _upgraded_lint(text)
    for legacy in LEGACY_GUARDS:
        block = rf"^{re.escape(legacy.strip(chr(10)))}$"  # whole lines, wherever they are
        text = re.sub(block, lambda _: GUARD.strip("\n"), text, flags=re.MULTILINE)
    lines = text.splitlines()
    shared = _harness_recipes()
    guard = _guard_lines(lines)
    blocks = {
        name: outside
        for name, bs in _blocks(lines).items()
        if name in shared and (outside := [b for b in bs if b[1] not in guard])
    }
    custom = [
        name
        for name, bs in blocks.items()
        if not all(_is_shared(name, _recipe(lines, b), shared[name]) for b in bs)
    ]
    if custom:
        raise MigrationError(
            "; ".join(f"{name}: customised in Makefile" for name in sorted(custom))
            + " (move the custom part into a project target, then re-run)"
        )
    if INCLUDE in lines and not blocks:
        return None if text == original else text
    drop: set[int] = set()
    for first, _, end in (b for bs in blocks.values() for b in bs):
        stop = end + 1 if end < len(lines) and not lines[end].strip() else end
        drop |= set(range(first, stop))
    kept = [line for i, line in enumerate(lines) if i not in drop]
    body = "\n".join(kept).rstrip("\n") + "\n"
    return body if INCLUDE in kept else body + GUARD


def _guard_lines(lines: list[str]) -> set[int]:
    """Indexes of the lines of the GUARD block: its fallback rules are not copies."""
    guard = GUARD.strip("\n").splitlines()
    n = len(guard)
    for i in range(len(lines) - n + 1):
        if lines[i : i + n] == guard:
            return set(range(i, i + n))
    return set()


def _origins(root: Path) -> dict[str, str]:
    out = subprocess.run(
        ["make", "-pn", "-f", "Makefile", "__harness_none__"],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    ).stdout
    found: dict[str, str] = {}
    current = None
    for line in out.splitlines():
        rule = re.match(r"^([A-Za-z0-9_.-]+):", line)
        if rule:
            current = rule.group(1)
            continue
        src = re.match(r"^#\s+recipe to execute \(from '([^']+)', line \d+\):", line)
        if src and current:
            found[current] = src.group(1)
    return found


def _verify(root: Path) -> None:
    origins = _origins(root)
    wrong = [t for t in _harness_recipes() if origins.get(t) != "harness/harness.mk"]
    wrong += [t for t, src in origins.items() if src not in ("Makefile", "harness/harness.mk")]
    if wrong:
        raise MigrationError(f"make -pn shows unexpected definitions: {', '.join(sorted(wrong))}")


STATES = ("installed", "absent", "nofile")


def _check_entry(tset: str, rel: str, entry: object) -> str | None:
    """Why one record entry is invalid, or None."""
    tpl = next((t for t in _templates.load(tset) if t.path == rel), None)
    if tpl is None:
        return f"{rel}: not a managed file"
    if not isinstance(entry, dict):
        return f"{rel}: entry is not an object"
    if entry.get("id") != tpl.id or entry.get("mode") != tpl.mode:
        return f"{rel}: id/mode do not match the manifest ({tpl.id}, {tpl.mode})"
    state = entry.get("state")
    if state not in STATES:
        return f"{rel}: unknown state {state!r}"
    return _check_installed(rel, tpl, entry) if state == "installed" else None


def _check_installed(rel: str, tpl: _templates.Template, entry: dict[str, Any]) -> str | None:
    version = entry.get("version")
    if not isinstance(version, str) or version not in tpl.versions:
        return f"{rel}: unknown version {version!r}"
    if entry.get("sha256") != _templates.sha256(tpl.versions[version]):
        return f"{rel}: sha256 does not match version {version}"
    return None


def _read_record(root: Path) -> dict[str, Any] | None:
    """The validated record, None when absent. Raises MigrationError when invalid."""
    path = root / RECORD
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise MigrationError(f"{RECORD} is not valid JSON ({exc}); resolve by hand") from exc
    problems: list[str] = []
    if not isinstance(data, dict):
        raise MigrationError(f"{RECORD} is not a JSON object; resolve by hand")
    level, tset, entries = data.get("migration_level"), data.get("set"), data.get("templates")
    if not isinstance(level, int) or isinstance(level, bool) or level < 0:
        problems.append(f"migration_level {level!r} is not a non-negative integer")
    if tset not in _templates.SETS:
        problems.append(f"set {tset!r} is not one of {', '.join(_templates.SETS)}")
    if not isinstance(entries, dict):
        problems.append("templates is not an object")
    elif tset in _templates.SETS:
        problems += [p for rel, e in entries.items() if (p := _check_entry(str(tset), rel, e))]
        problems += [
            f"{t.path}: missing from the record"
            for t in _templates.load(str(tset))
            if t.path not in entries
        ]
    if problems:
        raise MigrationError(f"{RECORD} is invalid: " + "; ".join(problems) + "; resolve by hand")
    return data


# ── backups out of git (user decision A: .git/info/exclude) ──────────────────

IGNORE_ENTRY = ".harness/migrations/"
EXCLUDE_LINKED = "git's info/exclude is linked to another file; make it a file of its own"


def _git(root: Path, *args: str) -> str | None:
    res = subprocess.run(
        ["git", "-C", str(root), *args], text=True, capture_output=True, check=False
    )
    return res.stdout.strip() if res.returncode == 0 else None


def _git_bytes(root: Path, *args: str) -> bytes:
    """For the names and contents of the project's files, which may not be text."""
    res = subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False)
    return res.stdout if res.returncode == 0 else b""


def exclude_target(root: Path) -> tuple[Path, str] | None:
    """(info/exclude file, anchored entry) for the repo holding root, None outside git."""
    top, git_path = (
        _git(root, "rev-parse", "--show-toplevel"),
        _git(root, "rev-parse", "--git-path", "info/exclude"),
    )
    if not top or not git_path:
        return None
    rel = root.resolve().relative_to(Path(top).resolve()).as_posix()
    prefix = "/" if rel == "." else f"/{rel}/"
    path = Path(git_path) if Path(git_path).is_absolute() else root / git_path
    return path.resolve(), prefix + IGNORE_ENTRY


def _exclude_plan(root: Path) -> str:
    target = exclude_target(root)
    if target is None:
        return (
            f"not a git repo: backups in {IGNORE_ENTRY} are not ignored; if you run git init "
            f"later, add {IGNORE_ENTRY} to .git/info/exclude before git add"
        )
    path, entry = target
    present = path.is_file() and entry in path.read_text("utf-8").splitlines()
    return f"{entry} already in {path}" if present else f"add {entry} to {path} (local, git-only)"


def _add_exclude(root: Path) -> None:
    target = exclude_target(root)
    if target is None:
        return
    path, entry = target
    text = path.read_text("utf-8") if path.is_file() else ""
    if entry in text.splitlines():
        return
    if not _exclude_is_the_clones(root):
        raise MigrationError(f"{EXCLUDE_LINKED}; nothing was changed")
    path.parent.mkdir(parents=True, exist_ok=True)
    sep = "" if not text or text.endswith("\n") else "\n"
    path.write_text(f"{text}{sep}{entry}\n", "utf-8")


# ── migration level: WARN only in M0a (plan 0.7) ─────────────────────────────


def check_level(root: Path) -> int:
    """Report the project's migration level; never fails (WARN only)."""
    return _check_level(root)


def _check_changelog(root: Path) -> None:
    """The changelog (docs/design/releases.md): one WARN until the human activates it."""
    if _changelog.activated(root):
        say("OK", "changelog activated (CHANGELOG.md, changelog.d/)")
    else:
        say("WARN", _changelog.not_activated_warning(root))


def _migrate_hint(root: Path) -> str:
    return f"bash {TOOLKIT}/install.sh {root} --migrate (dry-run first)"


def _claude_md(root: Path) -> str:
    path = root / "CLAUDE.md"
    return path.read_text("utf-8", errors="replace") if path.is_file() else ""


def _check_workflow(root: Path) -> None:
    """The rules reach the sessions (issue #137): WARN with the fix; writes nothing."""
    problem = _workflow.import_problem(_claude_md(root))
    if problem:
        say("WARN", f"{problem}; run {_migrate_hint(root)}")
    elif not _workflow.in_sync(root):
        say(
            "WARN",
            f"{_workflow.COPY}, which CLAUDE.md imports, is not a copy of the toolkit's rules: "
            "run bash harness/workflow_sync.sh (each new Claude session does)",
        )
    elif _git(root, "ls-files", "--", _workflow.COPY):
        say(
            "WARN",
            f"git tracks {_workflow.COPY}: the next toolkit update cannot reach it; untrack it "
            f"(git rm --cached {_workflow.COPY}) and commit",
        )
    else:
        say("OK", f"CLAUDE.md imports {_workflow.COPY}, equal to the toolkit's")


def _check_level(root: Path) -> int:
    hint = _migrate_hint(root)
    try:
        record = _read_record(root)
    except MigrationError as exc:
        say("WARN", f"{exc} -- see {hint}")
        return 0
    if record is None:
        say("WARN", f"no {RECORD}: register the copied harness files with {hint}")
        return 0
    level = int(record["migration_level"])
    if level < REQUIRED_MIGRATION_LEVEL:
        say("WARN", f"migration level {level} < required {REQUIRED_MIGRATION_LEVEL}: run {hint}")
    else:
        say("OK", f"migration level {level} (required {REQUIRED_MIGRATION_LEVEL})")
    return 0


def _with_fragment(tpl: _templates.Template, text: str) -> str:
    """`text` with the current version of an absent fragment added."""
    if tpl.id == "claude-import":
        return f"{_workflow.IMPORT}\n\n" + text
    if tpl.id == "agents-pointer":
        return text.rstrip("\n") + "\n" + POINTER
    raise MigrationError(f"{tpl.path}: no rule to add fragment {tpl.id}")


def _with_import(tpl: _templates.Template, state: _templates.State, text: str) -> str:
    """CLAUDE.md with the current import and without the old one. Raises when the old one is
    not as the template writes it: that text is the project's."""
    new = _with_fragment(tpl, text) if state.kind == "absent" else _workflow.upgraded(text)
    if _workflow.import_problem(new):
        raise MigrationError(
            f"{tpl.path}: {_workflow.OLD_IMPORT} is not alone in its line, or is inside a code "
            f"block or a comment: put {_workflow.IMPORT} in a line of its own instead, by hand, "
            "then re-run; nothing was changed"
        )
    return new


def build_record(root: Path, tset: str, texts: dict[str, str]) -> dict[str, Any]:
    """The record describing `texts` (rel path -> content; missing = file absent)."""
    entries: dict[str, Any] = {}
    for tpl in _templates.load(tset):
        if tpl.path in texts:
            text = texts[tpl.path]
            if tpl.mode == "whole":
                ver = next((v for v, b in tpl.versions.items() if b == text), None)
                state = _templates.State("installed", ver) if ver else _templates.State("stop")
            else:
                ver = _templates.fragment_version(tpl, text)
                state = _templates.State("installed" if ver else "absent", ver)
        else:
            state = _templates.State("absent" if tpl.mode == "whole" else "nofile")
        entries[tpl.path] = _templates.record_entry(tpl, state)
    return {"migration_level": MIGRATION_LEVEL_RECORDED, "set": tset, "templates": entries}


def _managed_text(tpl: _templates.Template, state: _templates.State, path: Path) -> str | None:
    """What the migration writes in <path>, None when nothing (the Makefile has its own rules)."""
    if tpl.mode == "whole":
        outdated = state.kind == "absent" or state.version != tpl.current
        return tpl.current_text if outdated else None
    if tpl.path == "Makefile" or state.kind == "nofile":
        return None
    text = path.read_text("utf-8")
    if tpl.id == "claude-import":
        new = _with_import(tpl, state, text)
        return new if new != text else None
    return _with_fragment(tpl, text) if state.kind == "absent" else None


def _plan(root: Path) -> dict[str, str]:
    """Every harness-owned file the migration would write, with its new text."""
    record = _read_record(root)
    tset = str(record["set"]) if record else _templates.detect_set(root)
    templates = _templates.load(tset)
    recorded = record["templates"] if record else {}
    states = {t.path: _templates.classify(t, root, recorded.get(t.path)) for t in templates}
    problems = [s.problem for s in states.values() if s.kind == "stop"]
    if problems:
        raise MigrationError("\n".join(problems) + "\nnothing was changed; resolve by hand")
    planned: dict[str, str] = {}
    python = tset == "templates"
    new = migrated_makefile((root / "Makefile").read_text("utf-8"), python_lint=python)
    if new is not None:
        planned["Makefile"] = new
    note = lint_note(new or (root / "Makefile").read_text("utf-8")) if python else None
    if note:
        say("WARN", note)
    for tpl in templates:
        state, path = states[tpl.path], root / tpl.path
        new_text = _managed_text(tpl, state, path)
        if new_text is not None:
            planned[tpl.path] = new_text
    texts = {
        t.path: planned[t.path] if t.path in planned else (root / t.path).read_text("utf-8")
        for t in templates
        if t.path in planned or (root / t.path).is_file()
    }
    new_record = build_record(root, tset, texts)
    if record:
        new_record["migration_level"] = record.get("migration_level", 0)
    if new_record != record:
        planned[RECORD.as_posix()] = json.dumps(new_record, indent=2) + "\n"
    return planned


def register(root: Path, tset: str) -> int:
    """Fresh install: record what install.sh copied (no backup: nothing existed)."""
    path = root / RECORD
    if path.exists():
        say("OK", f"{RECORD} kept")
        return 0
    templates = _templates.load(tset)
    problems = [
        s.problem for t in templates if (s := _templates.classify(t, root, None)).kind == "stop"
    ]
    if problems:
        say("WARN", "record not written: " + "; ".join(problems) + " (run --migrate)")
        return 0
    texts = {
        t.path: (root / t.path).read_text("utf-8") for t in templates if (root / t.path).is_file()
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(build_record(root, tset, texts), indent=2) + "\n", "utf-8")
    return 0


# ── links: verified, never written (plan 0.7, 0.11 d) ────────────────────────


def skills_wanted(root: Path) -> _skill_links.Wanted | None:
    """The links and notices of a project with one link per skill; None with the single
    link, also while git tracks one that is not on disk."""
    try:
        if not _skill_links.per_skill(root):
            return None
        if not os.path.lexists(root / _skill_links.SKILLS) and _tracks_single_link(root):
            return None
        return _skill_links.wanted(root)
    except _config.ConfigError as exc:
        raise MigrationError(
            f"{exc}; it decides the links of .claude/skills: correct it, then re-run "
            "(nothing was changed)"
        ) from exc


def unlinked_packs(root: Path) -> str:
    """A project installed before it chose its packs: Claude does not get them. Why, and
    the command, or "". A harness.toml that cannot be read is said by the standards step."""
    try:
        packs = _config.load_standards(root)
    except _config.ConfigError:
        return ""
    if not packs or not (root / _skill_links.SKILLS).is_symlink():
        return ""
    return (
        "harness.toml chooses packs that do not reach Claude "
        f"({', '.join(map(repr, packs))}): .claude/skills is one link to all of the toolkit's "
        f"skills/. Run bash {TOOLKIT}/install.sh {root} --migrate-skills (dry-run), then with "
        "--apply"
    )


def _tracks_single_link(root: Path) -> bool:
    listed = _git_bytes(root, "ls-files", "-z", "--", _skill_links.SKILLS)
    return listed.split(b"\0")[0] == _skill_links.SKILLS.encode()


def project_links(want: _skill_links.Wanted | None) -> dict[str, str]:
    """rel link path -> toolkit entry, in the shape of the project."""
    if want is None:
        return dict(LINKS)
    return {rel: e for rel, e in LINKS.items() if rel != _skill_links.SKILLS} | want.links


def expected_links(root: Path) -> dict[str, Path]:
    """rel link path -> toolkit path it must resolve to."""
    return {rel: TOOLKIT / e for rel, e in project_links(skills_wanted(root)).items()}


def check_links(root: Path) -> None:
    wrong = []
    for rel, target in expected_links(root).items():
        path = root / rel
        if not path.is_symlink():
            wrong.append(f"{rel}: missing (expected a link to {target})")
        elif path.resolve() != target.resolve():
            wrong.append(f"{rel}: points to {os.readlink(path)} (expected {target})")
    if wrong:
        raise MigrationError(
            "; ".join(wrong) + f" -- fix the links first (make harness-link, or bash "
            f"{TOOLKIT}/install.sh {root} --link), the migration never changes links"
        )


# ── portable links: one anchor per clone (fix/portable-links) ────────────────


def link_target(rel: str, entry: str) -> str:
    """The target `rel` has in every clone: relative, through the anchor."""
    return os.path.relpath(f"{ANCHOR}/{entry}", os.path.dirname(rel) or ".")


def _in_repo(root: Path) -> bool:
    """Inside a git work tree. Only "not a git repository" means outside: any other
    error (dubious ownership, a broken .git) stops the command."""
    res = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--git-dir"],
        text=True,
        capture_output=True,
        check=False,
    )
    if res.returncode == 0:
        return True
    if "not a git repository (or any" in res.stderr:  # discovery found none (no GIT_DIR)
        return False
    raise MigrationError(f"git fails here ({res.stderr.strip()}); nothing was changed")


def _tracked(root: Path, rel: str) -> bool:
    """Tracked by git; outside a repo nothing is. A git error stops the command: a
    misread index would let it rewrite a tracked link."""
    if not _in_repo(root):
        return False
    res = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--", rel],
        text=True,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0:
        raise MigrationError(f"git cannot list {rel} ({res.stderr.strip()}); nothing was changed")
    return bool(res.stdout)


def _check_link_dirs(root: Path) -> None:
    """Refuse the toolkit itself, a linked .harness/ or .claude/ (writes would land
    outside the project) and a tracked anchor (one machine's path, shared)."""
    if root.resolve() == TOOLKIT.resolve():
        raise MigrationError("the target cannot be the toolkit itself; nothing was changed")
    if not root.is_dir():
        raise MigrationError(f"{root} is not a directory (the project's clone)")
    for rel in (".harness", ".claude"):
        if (root / rel).is_symlink():
            raise MigrationError(f"{rel} is a link; refusing (nothing was changed)")
        if os.path.lexists(root / rel) and not (root / rel).is_dir():
            raise MigrationError(f"{rel} is not a directory; refusing (nothing was changed)")
    if _tracked(root, ANCHOR):
        raise MigrationError(
            f"{ANCHOR} is tracked by git (one machine's path, shared with every clone): "
            f"untrack it (git rm --cached {ANCHOR}) and commit, then re-run; nothing was changed"
        )


def _require_human(what: str) -> None:
    """A defence behind the Bash guard, which cannot see an indirect call (a Makefile
    recipe, a copy of this script)."""
    agent = next((var for var in _changelog.AGENT_ENV if os.environ.get(var)), None)
    if agent is not None:
        raise MigrationError(
            f"{what} is the human's: refused inside an agent session ({agent} is set). "
            "Run it from your own terminal"
        )


def _is_link_to(path: Path, target: str) -> bool:
    return path.is_symlink() and os.readlink(path) == target


def _make_link(path: Path, target: str) -> None:
    """Atomically (re)point `path` at `target` (a link is replaced, never followed),
    through a temporary name of its own (never another file's)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.link-{os.getpid()}-{secrets.token_hex(4)}")
    tmp.symlink_to(target)  # raises if the name exists: nothing else is touched
    try:
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def _not_links(root: Path, rels: list[str]) -> None:
    real = [rel for rel in rels if os.path.lexists(root / rel) and not (root / rel).is_symlink()]
    if real:
        raise MigrationError(
            f"{', '.join(real)}: not a link (a real file or directory); move it away, then "
            "re-run. Nothing was changed"
        )


def _ignored(root: Path, rel: str) -> bool:
    """Git's effective decision (every ignore source, negations included)."""
    res = subprocess.run(
        ["git", "-C", str(root), "check-ignore", "-q", "--", rel], capture_output=True
    )
    return res.returncode == 0


def _reincluded(root: Path, rel: str) -> bool:
    """A .gitignore of the project (`!rel`) decides against ignoring it: no entry of
    info/exclude can change that. The user's own excludes file weighs less than that entry
    (git names it by its absolute path)."""
    rule = _git(root, "check-ignore", "-v", "--no-index", "--", rel) or ""
    return re.match(r"(?!/)(.*/)?\.gitignore:\d+:!", rule) is not None


def _exclude_local(root: Path, rels: list[str], always: bool = False) -> list[str]:
    """Keep each untracked `rel` out of git: info/exclude unless an ignore rule already
    covers it (always: even so, for the branches without that rule). Returns the entries it
    added."""
    target = exclude_target(root)
    if target is None:
        return []
    path, entry = target
    prefix = entry[: -len(IGNORE_ENTRY)]
    text = path.read_text("utf-8") if path.is_file() else ""
    added = [
        f"{prefix}{rel}"
        for rel in rels
        if (always or not _ignored(root, rel)) and f"{prefix}{rel}" not in text.splitlines()
    ]
    if added:
        path.parent.mkdir(parents=True, exist_ok=True)
        sep = "" if not text or text.endswith("\n") else "\n"
        path.write_text(text + sep + "".join(f"{line}\n" for line in added), "utf-8")
    return added


def _visible(root: Path, rels: list[str]) -> list[str]:
    """The machine-local entries git would still show (a .gitignore negation)."""
    if not _in_repo(root):
        return []
    return [rel for rel in rels if not _ignored(root, rel)]


def _stale_tracked(root: Path, links: dict[str, str]) -> list[str]:
    """Tracked links whose target is not the portable one (an absolute path, mostly)."""
    return [
        rel
        for rel, entry in links.items()
        if _tracked(root, rel) and not _is_link_to(root / rel, link_target(rel, entry))
    ]


def _migrate_links_hint(root: Path) -> str:
    return (
        f"run once bash {TOOLKIT}/install.sh {root} --migrate-links (dry-run), then with "
        "--apply, and commit it"
    )


def _exclude_is_the_clones(root: Path) -> bool:
    """info/exclude is the git dir's own file: through a link of either kind, the entry
    would go into a file of the project, or of the user."""
    common, path = (
        _git(root, "rev-parse", "--git-common-dir"),
        _git(root, "rev-parse", "--git-path", "info/exclude"),
    )
    if common is None or path is None:
        return True  # outside git nothing is written
    exclude = root / path
    if exclude.resolve() != (root / common).resolve() / "info" / "exclude":
        return False
    return not exclude.exists() or exclude.stat().st_nlink == 1


def _ignore_problem(root: Path, rel: str = _workflow.COPY) -> str:
    """Why git would still show `rel`, a file of this clone only, or ""; it writes nothing."""
    if _reincluded(root, rel):
        return "an ignore rule of the project re-includes it in git; drop that rule"
    if not _ignored(root, rel) and not _exclude_is_the_clones(root):
        return EXCLUDE_LINKED
    return ""


def _keep_out(root: Path, rel: str) -> str:
    """Keep `rel`, a file of this clone only, out of git; why it cannot be, or ""."""
    if _tracked(root, rel):
        return f"git tracks it; untrack it (git rm --cached {rel}) and commit"
    problem = _ignore_problem(root, rel)
    if not problem:
        _exclude_local(root, [rel])
        problem = "git still shows it" if _visible(root, [rel]) else ""
    return problem


def _copy_dir_problem(root: Path) -> str:
    """Why what is at the path of the workflow copy may be a file of another place, or ""."""
    return ".harness is a link" if (root / _workflow.COPY).parent.is_symlink() else ""


def _copy_problem(root: Path) -> str:
    """Why the workflow copy cannot be written without touching the project's git tree or
    another place, or "". Keeps the copy out of git."""
    linked = _copy_dir_problem(root)
    if linked:
        return linked
    if (root / _workflow.COPY).is_dir():
        return "it is a directory; move it away"
    return _keep_out(root, _workflow.COPY)


def _sync_copy(root: Path) -> str:
    """Make the workflow copy equal to the toolkit's; why it could not, or ""."""
    try:
        problem = _copy_problem(root)
        if not problem:
            _workflow.write(root)
    except (MigrationError, OSError) as exc:
        return str(exc)
    return problem


def sync_workflow(root: Path) -> int:
    """The SessionStart hook: the copy that CLAUDE.md imports, made or updated (issue #137).
    Never fails: what it prints goes into the session, which can read the toolkit's file."""
    text = _claude_md(root)
    if not _workflow.imports(text, _workflow.IMPORT):
        say(
            "WARN",
            f"{_workflow.import_problem(text)}. If those rules are not in your context, read "
            f"harness/WORKFLOW.md now. The human fixes it once: {_migrate_hint(root)}",
        )
    elif not _workflow.in_sync(root):
        failed = _sync_copy(root)
        if failed:
            say("WARN", f"{_workflow.COPY} not updated: {failed}. Read harness/WORKFLOW.md now")
        else:
            say(
                "OK",
                f"{_workflow.COPY} updated from the toolkit. If the rules in your context are "
                f"older, or there are none, read {_workflow.COPY} now",
            )
    return 0


def _prepare_copy(root: Path, quiet: bool = False) -> None:
    """The same for the commands that prepare a clone; nothing where it is not imported.
    quiet: only what goes wrong (install.sh prints its own rows)."""
    if not _workflow.imports(_claude_md(root), _workflow.IMPORT) or _workflow.in_sync(root):
        return
    failed = _sync_copy(root)
    if failed:
        say("WARN", f"{_workflow.COPY} not updated: {failed}")
    elif not quiet:
        say("OK", f"{_workflow.COPY} updated from the toolkit (this clone only, out of git)")


def _install_copy(root: Path) -> int:
    """install.sh's own step: a CLAUDE.md that it kept may not import the rules."""
    _prepare_copy(root, quiet=True)
    if _workflow.import_problem(_claude_md(root)):
        _check_workflow(root)
    return 0


def _keep_out_always(root: Path, rel: str) -> str:
    """The same in every branch, and for what a write that is killed leaves beside it."""
    problem = _keep_out(root, rel)
    if problem or not _exclude_is_the_clones(root):
        return problem or EXCLUDE_LINKED
    _exclude_local(root, [rel, _read_rules.TEMPORARY], always=True)
    shown = _visible(root, [rel, _read_rules.TEMPORARY])
    return f"an ignore rule re-includes {shown[0]} in git; drop that rule" if shown else ""


NO_REPO = "there is no git repository to keep it out of; after git init, run make harness-link"


def allow_reading(root: Path) -> int:
    """Let Claude read the skills and packs of this toolkit from this clone: what it adds is
    shown first. Never fails: without it only their auxiliary files cannot be read."""
    try:
        new = _read_rules.missing(root, TOOLKIT)
        problem = _keep_out_always(root, _read_rules.LOCAL) if _in_repo(root) else NO_REPO
        if new and not problem:
            _show_rules(new)
            _read_rules.add(root, new)
    except (_read_rules.LocalSettingsError, MigrationError, OSError) as exc:
        problem = str(exc)
    if problem:
        say("WARN", f"{_read_rules.LOCAL} not changed: {problem}. {_by_hand()}")
    return 0


def _show_rules(new: tuple[str, ...]) -> None:
    say(
        "OK",
        f"{_read_rules.LOCAL} (this clone only, out of git): Claude may read, not write, the "
        f"toolkit's skills and packs; permissions.allow {' '.join(f'+ {rule}' for rule in new)}",
    )


def _by_hand() -> str:
    try:
        wanted = ", ".join(_read_rules.rules(TOOLKIT))
    except _read_rules.LocalSettingsError:
        return "Claude cannot read the auxiliary files of the skills: move the toolkit"
    return f"For Claude to read the files of the skills, its permissions.allow needs {wanted}"


def _prepare_local_files(root: Path, only_links: bool) -> None:
    """The files of this clone only that a link command also makes."""
    if not only_links:
        allow_reading(root)
    _prepare_copy(root)


def link(root: Path, installer: bool = False, only_links: bool = False) -> int:
    """Link this clone to this toolkit: the anchor plus every link git does not track.
    installer: install.sh's own step, which writes the ignore entries itself.
    only_links: nothing else is written nor removed (what --migrate-links announces)."""
    what = "linking a clone to a toolkit (make harness-link)"
    if not installer:
        _require_human(what)
    _check_link_dirs(root)
    want = skills_wanted(root)
    links = project_links(want)
    if want is not None:
        _check_skills(root, want, notices=not installer and not only_links)
    stale = _stale_tracked(root, links)
    local = [rel for rel in links if rel not in stale and not _tracked(root, rel)]
    _not_links(root, [*local, ANCHOR])
    changed = [rel for rel in local if not _is_link_to(root / rel, link_target(rel, links[rel]))]
    anchor = root / ANCHOR
    if any(os.path.lexists(root / rel) for rel in changed) or (
        anchor.is_symlink() and anchor.resolve() != TOOLKIT.resolve()
    ):
        _require_human(what)  # a fresh install only creates; retargeting is the human's
    for rel in changed:
        _make_link(root / rel, link_target(rel, links[rel]))
    anchored = (root / ANCHOR).is_symlink() and (root / ANCHOR).resolve() == TOOLKIT.resolve()
    if not anchored:
        _make_link(root / ANCHOR, str(TOOLKIT))
        changed.append(ANCHOR)
    if want is not None and not only_links:
        _sync_skills(root, want, changed, installer)
    if installer:
        return 0
    _prepare_local_files(root, only_links)
    code = _link_report(root, _local_only(root, local, want), changed, _broken(root, links, stale))
    if want is not None and _versions_links(root):
        _print_skills_commit(root, want, [rel for rel in changed if rel in want.notices])
    unlinked = unlinked_packs(root)
    if unlinked:
        say("WARN", unlinked)
    return code


def _check_skills(root: Path, want: _skill_links.Wanted, notices: bool = False) -> None:
    """Refuse to write over what the project has of its own. notices: also those that are
    already there (where only missing ones are made, they are not touched)."""
    problem = _skill_links.folder_problem(root, want)
    taken = _skill_links.taken_links(root, want)
    if notices and not problem:
        taken += _skill_links.taken_notices(root, want)
    if taken:
        problem = (
            f"{', '.join(taken)}: not a link or notice made by the harness, whose own goes there"
        )
    if problem:
        raise MigrationError(f"{problem}; move it away, then re-run. Nothing was changed")


def _sync_skills(
    root: Path, want: _skill_links.Wanted, changed: list[str], installer: bool
) -> None:
    """The notices, and what the selection no longer asks for; adds what it writes to
    `changed`. The installer only creates: it also runs inside a session."""
    for problem in (*want.unknown, *want.unusable):
        say("WARN", problem)
    states = _skill_links.notice_states(root, want)
    wrong = states.get(_skill_links.MISSING, [])
    if not installer:
        wrong += states.get(_skill_links.OUTDATED, [])
    for rel in _skill_links.taken_notices(root, want):  # only the installer gets here
        say("WARN", f"{rel} is not made by the harness: kept, and its pack has no notice")
    _skill_links.write_notices(root, {rel: want.notices[rel] for rel in wrong})
    changed += wrong
    for rel in _skill_links.outside(root):
        say("WARN", f"{rel} leads outside packs/ and skills/ of the toolkit: delete it")
    if not installer:
        _remove_leftovers(root, want)


def _remove_leftovers(root: Path, want: _skill_links.Wanted) -> None:
    left = _skill_links.leftovers(root, want, lambda rel: _tracked(root, rel)).removable
    for rel in left:
        (root / rel).unlink()
    if left:
        say("OK", f"removed, no longer chosen: {', '.join(left)}")


def _versions_links(root: Path) -> bool:
    """The project shares its harness links in git (.claude/skills may hold its own)."""
    return any(_tracked(root, rel) for rel in LINKS if rel != _skill_links.SKILLS)


def _local_only(root: Path, local: list[str], want: _skill_links.Wanted | None) -> list[str]:
    """What stays out of git: every link it does not track; the links and notices of the
    skills only where the other links are not versioned either."""
    if want is None:
        return local
    if _versions_links(root):
        return [rel for rel in local if rel not in want.links]
    ours = [rel for rel in _skill_links.made_here(root, want) if not _tracked(root, rel)]
    return list(dict.fromkeys([*local, *ours]))


def _removed_not_committed(root: Path, want: _skill_links.Wanted) -> list[str]:
    """What the harness made, git still has and is no longer on disk nor asked for: removed
    by this run or an earlier one. Never a file of the project's own."""
    if not want.complete:
        return []
    folders = (_skill_links.SKILLS, _skill_links.RULES)
    gone = set(_git_bytes(root, "ls-files", "-z", "--deleted", "--", *folders).split(b"\0"))
    index = _git_bytes(root, "ls-files", "-z", "--stage", "--", *folders)  # deleted or not
    found: list[str] = []
    for entry in filter(None, index.split(b"\0")):
        info, _, name = entry.partition(b"\t")
        mode, blob, stage = info.decode().split()
        rel, link = os.fsdecode(name), mode == "120000"
        if name not in gone or stage != "0" or rel in want.links or rel in want.notices:
            continue
        if _skill_links.may_be_made(rel, link=link) and _skill_links.is_made_content(
            rel, _git_bytes(root, "cat-file", "blob", blob), link=link
        ):
            found.append(rel)
    return found


def _print_skills_commit(root: Path, want: _skill_links.Wanted, written: list[str]) -> None:
    """What the other clones still lack, or have and must lose: this project versions its
    links."""
    new = [rel for rel in _skill_links.made_here(root, want) if not _tracked(root, rel)]
    pending = [*new, *(rel for rel in written if rel not in new)]
    pending += _removed_not_committed(root, want)
    if not pending:
        return
    ignored = [rel for rel in new if _ignored(root, rel)]
    if ignored:
        say(
            "WARN",
            f"git ignores {', '.join(ignored)}, and this project versions its links: drop that "
            "ignore rule (.gitignore or .git/info/exclude), or the other clones do not get them",
        )
    print("this project versions its links: commit these together with harness.toml:")
    force = " -f" if ignored else ""
    print(f"  git add -A{force} -- {' '.join(shlex.quote(rel) for rel in pending)}")


def unshared(root: Path) -> int:
    """install.sh, once git knows of them: the links and notices an ignore rule left out of
    a project that versions them, or shows in one that does not."""
    want = skills_wanted(root)
    if want is None:
        return 0
    if _versions_links(root):
        _print_skills_commit(root, want, [])
        return 0
    ours = [rel for rel in _skill_links.made_here(root, want) if not _tracked(root, rel)]
    return _report_visible(_visible(root, ours))


def _report_visible(visible: list[str]) -> int:
    if not visible:
        return 0
    say(
        "FAIL",
        f"git still shows {', '.join(visible)} (an ignore rule re-includes it): drop "
        "that rule, then re-run",
        sys.stderr,
    )
    return 1


def local_entries(root: Path) -> int:
    """What install.sh keeps out of a repository with history, one per line."""
    want = skills_wanted(root)
    entries = list(LINKS)
    if want is not None:
        entries = [rel for rel in entries if rel != _skill_links.SKILLS]
        entries += [] if _versions_links(root) else _skill_links.made_here(root, want)
    print("\n".join([*entries, ANCHOR]))
    return 0


def _broken(root: Path, links: dict[str, str], stale: list[str]) -> dict[str, bool]:
    """Each stale link, and whether it leads elsewhere than its entry of this toolkit."""
    return {rel: (root / rel).resolve() != (TOOLKIT / links[rel]).resolve() for rel in stale}


def _link_report(root: Path, local: list[str], changed: list[str], stale: dict[str, bool]) -> int:
    excluded = _exclude_local(root, [*local, ANCHOR])
    if excluded:
        say("OK", f"kept out of git locally (info/exclude): {', '.join(excluded)}")
    say(
        "OK",
        f"linked to {TOOLKIT}: {', '.join(changed)}" if changed else f"already linked to {TOOLKIT}",
    )
    visible = _visible(root, [*local, ANCHOR])
    if _report_visible(visible):
        return 1
    broken = [rel for rel, elsewhere in stale.items() if elsewhere]
    if broken:
        say(
            "FAIL",
            f"versioned with another machine's absolute path, broken here: {', '.join(broken)}"
            f" (never rewritten by a link); {_migrate_links_hint(root)}",
            sys.stderr,
        )
        return 1
    if stale:
        say(
            "WARN",
            f"versioned with this machine's absolute path: {', '.join(stale)} (they break on "
            f"every other clone, machine or login); {_migrate_links_hint(root)}",
        )
    return 0


def _raw_target(path: Path) -> str:
    return os.readlink(path) if path.is_symlink() else "(missing)"


def _ignores_anchor(root: Path) -> bool:
    """The project's COMMITTED .gitignore names the anchor (what every clone gets; a
    dir-only `x/` does not match a link)."""
    return _names_anchor(_git(root, "show", "HEAD:./.gitignore") or "")


def _names_anchor(text: str) -> bool:
    return bool({ANCHOR, f"/{ANCHOR}"} & {line.strip() for line in text.splitlines()})


def _uncommitted(root: Path, rels: list[str]) -> list[str]:
    if not rels:
        return []  # `git status --` with no path would list the whole tree
    res = subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "status",
            "--porcelain",
            "-z",
            "--untracked-files=all",
            "--ignored=matching",
            "--",
            *rels,
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0:
        raise MigrationError(f"git status fails ({res.stderr.strip()}); nothing was changed")
    prefix = _git(root, "rev-parse", "--show-prefix") or ""  # git prints repo-root paths
    return [entry[3:].removeprefix(prefix) for entry in res.stdout.split("\0") if entry]


def _undo(root: Path, undo: list[tuple[str, str | bytes | None]]) -> list[str]:
    """Put back each changed entry, newest first: a link's old target, .gitignore's old
    bytes, or None (it did not exist). Returns the ones that could not be restored."""
    failed = []
    for rel, old in reversed(undo):
        if not _undo_one(root / rel, old):
            failed.append(rel)
    return failed


def _undo_one(path: Path, old: str | bytes | None) -> bool:
    try:
        if old is None:
            path.unlink(missing_ok=True)
        elif isinstance(old, bytes):
            path.write_bytes(old)
        else:
            _make_link(path, old)
    except OSError:
        return False
    return True


def _write_portable(root: Path, stale: dict[str, str], gitignore: bool) -> None:
    """Retarget every stale link, ignore the anchor and create it; on any error put back
    exactly what was changed (all or nothing), naming anything that could not be."""
    undo: list[tuple[str, str | bytes | None]] = []
    ignore = root / ".gitignore"
    anchor = root / ANCHOR
    try:
        for rel, target in stale.items():
            old_target = os.readlink(root / rel) if (root / rel).is_symlink() else None
            _make_link(root / rel, target)  # atomic: recorded once it is done
            undo.append((rel, old_target))
        if gitignore:
            old = ignore.read_bytes() if ignore.is_file() else None
            undo.append((".gitignore", old))  # before: a failed write may leave it partial
            sep = b"" if not old or old.endswith(b"\n") else b"\n"
            ignore.write_bytes((old or b"") + sep + f"{ANCHOR}\n".encode())
        old_anchor = os.readlink(anchor) if anchor.is_symlink() else None
        _make_link(anchor, str(TOOLKIT))
        undo.append((ANCHOR, old_anchor))
    except OSError as exc:
        raise _undone(root, undo, str(exc)) from exc
    if not _ignored(root, ANCHOR):
        raise _undone(root, undo, f"git still shows {ANCHOR} (an ignore rule re-includes it)")


def _undone(root: Path, undo: list[tuple[str, str | bytes | None]], why: str) -> MigrationError:
    """Undo every change and say how it went."""
    failed = _undo(root, undo)
    if failed:
        return MigrationError(
            f"{why}; put back all but these, fix them by hand: {', '.join(failed)}"
        )
    return MigrationError(f"{why}; every change put back")


def _guard_note(root: Path) -> str | None:
    """Every other clone is told to run `make harness-link`: unless the committed Makefile
    carries the current harness block (whose fallback offers it), --migrate must move it
    too, in the same commit. It runs after this one: its own check needs links that
    resolve here, which this migration provides (a customised block is the project's)."""
    committed = _git(root, "show", "HEAD:./Makefile")
    if committed is None and not os.path.lexists(root / "Makefile"):
        return None  # no Makefile at all: nothing offers harness targets to fall back from
    if GUARD.strip("\n") in (committed or ""):
        return None
    path = root / "Makefile"
    if path.is_file() and GUARD.strip("\n") in path.read_text("utf-8"):
        return "the Makefile is migrated here but not committed: commit it together with these"
    return (
        "the committed Makefile lacks the current harness block, whose fallback offers make "
        "harness-link to every other clone: after this, run bash "
        f"{TOOLKIT}/install.sh {root} --migrate (dry-run, then --apply) and commit its files "
        "together with these"
    )


class _LinksPlan(NamedTuple):  # a NamedTuple: tests load this module without sys.modules
    stale: dict[str, str]  # tracked links this run retargets, and their portable target
    gitignore: bool  # this run appends the anchor rule to .gitignore
    writes: list[str]  # what this run writes (checked clean first)
    files: list[str]  # what the commit must carry


def _links_plan(root: Path) -> _LinksPlan:
    """Check the project and work out the migration (raises, writes nothing)."""
    _check_link_dirs(root)
    ignore = root / ".gitignore"
    if ignore.is_symlink() or (os.path.lexists(ignore) and not ignore.is_file()):
        raise MigrationError(".gitignore is not a regular file; refusing (nothing was changed)")
    want = skills_wanted(root)
    if want is not None:
        _check_skills(root, want)
    links = project_links(want)
    stale = {rel: link_target(rel, links[rel]) for rel in _stale_tracked(root, links)}
    _not_links(root, [*links, ANCHOR])  # the untracked ones too: link() makes them after
    tracked = any(_tracked(root, rel) for rel in links)
    in_tree = ignore.is_file() and _names_anchor(ignore.read_text("utf-8"))
    if tracked and in_tree and not _ignored(root, ANCHOR):
        raise MigrationError(
            f".gitignore names {ANCHOR} but a later rule re-includes it: drop that rule, then "
            "re-run; nothing was changed"
        )
    gitignore = tracked and not in_tree
    # The commit carries the stale links, .gitignore while HEAD's lacks the rule or this
    # run writes it, and any link already moved here but not committed.
    head_rule = _ignores_anchor(root)
    writes = [*stale, *([".gitignore"] if tracked and (gitignore or not head_rule) else [])]
    moved = [
        rel
        for rel, entry in links.items()
        if rel not in stale and _retargeted_since_head(root, rel, link_target(rel, entry))
    ]
    return _LinksPlan(stale, gitignore, writes, [*writes, *moved])


def migrate_links(root: Path, apply: bool = False, yes: bool = False) -> int:
    """Versioned absolute links -> the portable shape (dry-run unless apply)."""
    plan = _links_plan(root)
    note = _guard_note(root)
    if not plan.stale and not plan.gitignore:
        return _nothing_to_write(root, plan.files, note, apply)
    lines = [
        f"  {rel}: {_raw_target(root / rel)} -> {target}" for rel, target in plan.stale.items()
    ]
    if plan.gitignore:
        lines.append(f"  .gitignore: + {ANCHOR}")
    lines.append(f"  {ANCHOR} -> {TOOLKIT} (this clone only, ignored by git)")
    if not apply:
        print("\n".join(lines))
        say("OK", "dry-run, nothing written")
        print(f"to write it: bash {TOOLKIT}/install.sh {root} --migrate-links --apply")
    else:
        _apply_links(root, plan, lines, yes)
    if note:
        say("WARN", note)
    return 0


def _link_untracked(root: Path) -> None:
    """This clone linked too (the anchor and the links git does not track): --migrate
    checks them all, and they must resolve here."""
    links = project_links(skills_wanted(root))
    local = {rel: link_target(rel, e) for rel, e in links.items() if not _tracked(root, rel)}
    anchor = root / ANCHOR
    anchored = anchor.is_symlink() and anchor.resolve() == TOOLKIT.resolve()
    if not anchored or any(not _is_link_to(root / r, t) for r, t in local.items()):
        link(root, only_links=True)


def _with_migrate(root: Path) -> list[str]:
    """--migrate's files that belong in the same commit while HEAD's Makefile guard is
    old: what it would write here, and what it wrote (or a hand edit changed) and nobody
    committed. Reviewed by the human, as they may hold other edits too."""
    if _guard_note(root) is None:
        return []
    written = _uncommitted(root, [*_last_migration_files(root), "Makefile"])
    return list(dict.fromkeys([*_migrate_files(root), *written]))


def _nothing_to_write(root: Path, pending: list[str], note: str | None, apply: bool) -> int:
    if apply:
        _require_human("--migrate-links --apply")
        _link_untracked(root)
    pending = list(dict.fromkeys([*pending, *_with_migrate(root)]))
    if apply and pending:
        _check_nothing_staged(root)
    if not pending:
        say("OK", "links already portable: nothing to change (each clone: make harness-link)")
        return 0
    say("OK", f"nothing to write; not committed yet: {', '.join(pending)}")
    _print_commit(root, [], pending)
    if note:
        say("WARN", note)
    return 0


def _check_nothing_staged(root: Path) -> None:
    """The migration is committed on its own with a plain commit: nothing else may be
    staged anywhere in the repo (a monorepo's other dirs included)."""
    if not _in_repo(root):
        return
    res = subprocess.run(
        ["git", "-C", str(root), "diff", "--cached", "--name-only", "--no-relative", "-z"],
        text=True,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0:
        raise MigrationError(f"git diff --cached fails ({res.stderr.strip()}); nothing was changed")
    staged = [rel for rel in res.stdout.split("\0") if rel]
    if staged:
        raise MigrationError(
            f"already staged: {', '.join(staged)}; the migration is committed on its own: "
            "commit or unstage them first; nothing was changed"
        )


def _apply_links(root: Path, plan: _LinksPlan, lines: list[str], yes: bool) -> None:
    _require_human("--migrate-links --apply")
    dirty = _uncommitted(root, plan.writes)
    if dirty:
        raise MigrationError(
            f"uncommitted changes in {', '.join(dirty)}: commit or discard them first; "
            "nothing was changed"
        )
    _check_nothing_staged(root)
    _confirm(yes, "retarget the links?\n" + "\n".join(lines) + "\n")
    _write_portable(root, plan.stale, plan.gitignore)
    say("OK", f"links are portable: {', '.join(plan.files)} changed, {ANCHOR} linked here")
    _link_untracked(root)
    review = [rel for rel in plan.files if rel not in plan.writes]  # moved before this run
    _print_commit(root, plan.writes, list(dict.fromkeys([*review, *_with_migrate(root)])))


def _last_migration_files(root: Path) -> list[str]:
    """The files the last applied --migrate wrote (its manifest), [] when none."""
    manifests = sorted((root / MIGRATIONS).glob("*/manifest.json"))
    for path in reversed(manifests):
        data = _read_manifest(path)
        entries = data.get("entries", {})
        if data.get("status") == "applied" and isinstance(entries, dict):
            return [rel for rel in entries if rel != "__dirs__"]
    return []


def _read_manifest(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _migrate_files(root: Path) -> list[str]:
    """What --migrate would write here (links resolve now), [] when it cannot tell."""
    try:
        return list(_plan(root))
    except (MigrationError, OSError):
        return []


def _retargeted_since_head(root: Path, rel: str, portable: str) -> bool:
    """A link this migration moved and nobody committed yet: portable here, not in HEAD
    (a deletion or an untracking is the human's own change, never reported as ours)."""
    head = _git(root, "cat-file", "blob", f"HEAD:./{rel}")
    return (
        head is not None
        and head != portable
        and _is_link_to(root / rel, portable)
        and (_tracked(root, rel))
    )


def _print_commit(root: Path, written: list[str], review: list[str]) -> None:
    """How to commit it on its own: `written` was clean before this run wrote it (only
    its change goes in); `review` may hold other edits, so the human stages it by hunk.
    A plain commit, so what is staged is exactly what is committed."""

    def quoted(rels: list[str]) -> str:
        return " ".join(shlex.quote(rel) for rel in rels)

    new = [rel for rel in review if _git(root, "cat-file", "-e", f"HEAD:./{rel}") is None]
    written = [*written, *new]  # a file new since HEAD is wholly the migration's
    review = [rel for rel in review if rel not in new]  # `git add -p` skips new files
    lines = [
        "commit it on its own, on the base branch (before the next close):",
        f"  cd {shlex.quote(str(root))}",
    ]
    if written:
        lines.append(f"  git add -- {quoted(written)}")
    if review:
        lines.append(f"  git add -p -- {quoted(review)}   # review: stage only the harness change")
    lines += [
        "  git diff --cached --stat   # nothing else staged",
        "  git commit -m 'chore: portable harness links'",
        "then merge the base branch into open branches; every other clone or worktree runs "
        "make harness-link once",
    ]
    print("\n".join(lines))


def _claude_home() -> Path:
    return Path(os.environ.get("CLAUDE_HOME") or Path.home() / ".claude")


def link_snapshot(root: Path) -> dict[str, tuple[str, str]]:
    """Type + exact (unresolved) target of every link in the project and ~/.claude."""
    snap: dict[str, tuple[str, str]] = {}
    for label, base in (("project", root), ("claude_home", _claude_home())):
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            for name in dirnames + filenames:
                path = Path(dirpath) / name
                if path.is_symlink():
                    snap[f"{label}:{path.relative_to(base).as_posix()}"] = (
                        "link",
                        os.readlink(path),
                    )
    return snap


# ── transaction ──────────────────────────────────────────────────────────────


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_target(root: Path, rel: str) -> Path:
    """Allow-listed path whose own entry and parents inside the project are not links."""
    if rel not in ALLOWED and not rel.startswith(".harness/"):
        raise MigrationError(f"{rel}: not a harness-owned file")
    path = root / rel
    for part in [path, *path.parents]:
        if part == root:
            break
        if part.is_symlink():
            raise MigrationError(f"{rel}: {part.relative_to(root)} is a link; refusing to write")
    return path


def _check_backup_dir(root: Path, name: str | None = None) -> None:
    """.harness/, .harness/migrations/ and the migration's own dir must be real dirs
    (or absent): a link there would read or write backups outside the project."""
    rels = [MIGRATIONS.parent, MIGRATIONS] + ([MIGRATIONS / name] if name else [])
    for rel in rels:
        if (root / rel).is_symlink():
            raise MigrationError(f"{rel.as_posix()} is a link; refusing (nothing was changed)")


def _confirm(yes: bool, what: str) -> None:
    if yes:
        return
    if not sys.stdin.isatty():
        raise MigrationError("no terminal to confirm: re-run with --yes (human only)")
    if input(f"{what} [y/N] ").strip().lower() != "y":
        raise MigrationError("not confirmed")


def _diff(root: Path, planned: dict[str, str]) -> str:
    out: list[str] = []
    for rel, new in planned.items():
        path = root / rel
        old = path.read_text("utf-8") if path.is_file() else ""
        out += difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            "/dev/null" if not path.exists() else f"a/{rel}",
            f"b/{rel}",
        )
    return "".join(out)


def _write_manifest(backup: Path, manifest: dict[str, Any]) -> None:
    """Atomic: the old manifest stays intact if the write fails."""
    tmp = backup / ".manifest.json.m0a-tmp"
    try:
        tmp.write_text(json.dumps(manifest, indent=2) + "\n", "utf-8")
        os.replace(tmp, backup / "manifest.json")
    finally:
        tmp.unlink(missing_ok=True)


def _restore(root: Path, backup: Path, entries: dict[str, Any], done: list[str]) -> None:
    for rel in reversed(done):
        path = root / rel
        if entries[rel]["existed"]:
            shutil.copy2(backup / "files" / rel, path)
        elif path.exists():
            path.unlink()
    for d in sorted(entries.get("__dirs__", []), reverse=True):
        with contextlib.suppress(OSError):
            (root / d).rmdir()


def _apply(root: Path, planned: dict[str, str], name: str) -> Path:
    """Write every planned file or none; returns the backup dir (kept)."""
    targets = {rel: _safe_target(root, rel) for rel in planned}
    before = link_snapshot(root)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backup = root / MIGRATIONS / f"{stamp}-{name}"
    created_dirs = [
        p.relative_to(root).as_posix()
        for rel, t in targets.items()
        for p in reversed(t.parents)
        if root in p.parents and not p.exists() and not rel.startswith(".harness/")
    ]
    backup.mkdir(parents=True)
    entries: dict[str, Any] = {}
    for rel, path in targets.items():
        entries[rel] = {"existed": path.is_file(), "new_sha256": _sha(planned[rel].encode())}
        if path.is_file():
            (backup / "files" / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backup / "files" / rel)
    entries["__dirs__"] = sorted(set(created_dirs))
    manifest = {"migration": name, "status": "applying", "entries": entries}
    _write_manifest(backup, manifest)
    done: list[str] = []
    tmps: list[Path] = []
    try:
        for rel, path in targets.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".{path.name}.m0a-tmp")
            tmp.write_text(planned[rel], "utf-8")
            tmps.append(tmp)
        for rel, path in targets.items():
            os.replace(path.with_name(f".{path.name}.m0a-tmp"), path)
            done.append(rel)
        if "Makefile" in planned:
            _verify(root)
        if link_snapshot(root) != before:
            raise MigrationError("links changed during the migration")
        _write_manifest(backup, {**manifest, "status": "applied"})
    except (OSError, MigrationError) as exc:
        for tmp in tmps:
            tmp.unlink(missing_ok=True)
        _restore(root, backup, entries, done)
        with contextlib.suppress(OSError):  # stays "applying" (never "applied") if this fails
            _write_manifest(backup, {**manifest, "status": "failed"})
        raise MigrationError(f"{exc}; every file restored (backup kept in {backup})") from exc
    return backup


def _needs_copy(root: Path, planned: dict[str, str]) -> bool:
    """The migrated CLAUDE.md imports the copy. Raises where git, or what is there, would
    not let it be made and kept up to date, before anything of the project is written."""
    if not _workflow.imports(planned.get("CLAUDE.md", _claude_md(root)), _workflow.IMPORT):
        return False
    problem = _copy_problem(root)
    if problem:
        raise MigrationError(f"{_workflow.COPY} cannot be made: {problem}; nothing was changed")
    return True


def _apply_with_copy(root: Path, planned: dict[str, str], copy: bool) -> Path:
    """The migration and the copy that the new CLAUDE.md imports: both or none."""
    backup = _apply(root, planned, "templates")
    if not copy or _workflow.in_sync(root):
        return backup
    try:
        _workflow.write(root)
    except OSError as exc:
        _restore_all_or_nothing(root, backup, _read_manifest(backup / "manifest.json"))
        raise MigrationError(
            f"{_workflow.COPY} cannot be made: {exc}; every file restored"
        ) from exc
    return backup


def migrate(root: Path, apply: bool = False, yes: bool = False) -> int:
    check_links(root)
    _check_backup_dir(root)
    if not (root / "Makefile").is_file():
        raise MigrationError("the project has no Makefile")
    planned = _plan(root)
    if not planned:
        if apply and _needs_copy(root, planned):
            _prepare_copy(root)
            if not _workflow.in_sync(root):
                return 1  # it has said why
        say("OK", "already migrated: nothing to change")
        return 0
    if not apply:
        print(_diff(root, planned), end="")
        say("OK", f"dry-run, nothing written; would change: {', '.join(planned)}")
        if not _workflow.in_sync(root):
            say("OK", f"then makes {_workflow.COPY}, this clone's copy of the rules, out of git")
        say("OK", f"backups: {_exclude_plan(root)}")
        print(f"to write it: bash {TOOLKIT}/install.sh {root} --migrate --apply")
        return 0
    _confirm(yes, f"write {', '.join(planned)}?")
    copy = _needs_copy(root, planned)
    note = _exclude_plan(root)
    try:  # before any project file: backups never appear unignored
        _add_exclude(root)
    except OSError as exc:
        raise MigrationError(
            f"cannot write the info/exclude entry ({exc}); nothing changed"
        ) from exc
    backup = _apply_with_copy(root, planned, copy)
    say("OK" if not note.startswith("not a git") else "WARN", f"backups: {note}")
    say("OK", f"migrated: {', '.join(planned)} (rollback: --rollback {backup.name})")
    return 0


def _check_backup_parts(backup: Path, entries: dict[str, Any], files: list[str]) -> None:
    """Every backed-up file is present and readable before anything is undone."""
    missing = []
    for rel in files:
        if not entries[rel]["existed"]:
            continue
        try:
            (backup / "files" / rel).read_bytes()
        except OSError:
            missing.append(rel)
    if missing:
        raise MigrationError(
            f"backup incomplete or unreadable: {', '.join(missing)}; nothing undone"
        )


def _put_back(root: Path, applied: dict[str, bytes | None]) -> None:
    """Write the applied state back (file contents in memory; None = was absent)."""
    for rel, data in applied.items():
        path = root / rel
        if data is None:
            path.unlink(missing_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.m0a-tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)


def _restore_all_or_nothing(root: Path, backup: Path, manifest: dict[str, Any]) -> None:
    """Restore every file and mark the manifest rolled_back, or put the applied
    state back (the manifest stays "applied": the rollback can be retried)."""
    entries: dict[str, Any] = manifest["entries"]
    files = [rel for rel in entries if rel != "__dirs__"]
    applied = {rel: (root / rel).read_bytes() if (root / rel).is_file() else None for rel in files}
    before = link_snapshot(root)
    try:
        _restore(root, backup, entries, files)
        if link_snapshot(root) != before:
            raise MigrationError("links changed during the rollback")
        _write_manifest(backup, {**manifest, "status": "rolled_back"})
    except (OSError, MigrationError) as exc:
        _put_back(root, applied)
        raise MigrationError(f"{exc}; the migrated files were put back, nothing undone") from exc


def _drop_copy(root: Path) -> None:
    """Without its import, the copy of the toolkit's rules is left over. One that git tracks
    is the project's, and one behind a link is not this clone's."""
    copy = root / _workflow.COPY
    if _workflow.imports(_claude_md(root), _workflow.IMPORT) or not os.path.lexists(copy):
        return
    linked = _copy_dir_problem(root)
    if linked:
        say("WARN", f"{_workflow.COPY} not deleted: {linked}")
        return
    try:
        if not _tracked(root, _workflow.COPY):
            copy.unlink()
    except (MigrationError, OSError) as exc:
        say("WARN", f"{_workflow.COPY} is left over, delete it: {exc}")


def rollback(root: Path, name: str, apply: bool = False, yes: bool = False) -> int:
    backup = root / MIGRATIONS / name
    if "/" not in name:
        _check_backup_dir(root, name)
    if "/" in name or not (backup / "manifest.json").is_file():
        raise MigrationError(f"no migration named {name!r} in {MIGRATIONS}")
    manifest = json.loads((backup / "manifest.json").read_text("utf-8"))
    if manifest.get("status") != "applied":
        raise MigrationError(f"{name} is {manifest.get('status')!r}, not applied")
    entries: dict[str, Any] = manifest["entries"]
    files = [rel for rel in entries if rel != "__dirs__"]
    _check_backup_parts(backup, entries, files)
    edited = []
    for rel in files:
        path = _safe_target(root, rel)
        if not path.is_file() or _sha(path.read_bytes()) != entries[rel]["new_sha256"]:
            edited.append(rel)
    if edited:
        raise MigrationError(
            f"changed since the migration: {', '.join(edited)}; resolve by hand, nothing undone"
        )
    if not apply:
        for rel in files:
            say("OK", f"would {'restore' if entries[rel]['existed'] else 'delete'} {rel}")
        print(f"to undo it: bash {TOOLKIT}/install.sh {root} --rollback {name} --apply")
        return 0
    _confirm(yes, f"undo {name}?")
    imported = _workflow.imports(_claude_md(root), _workflow.IMPORT)
    _restore_all_or_nothing(root, backup, manifest)
    if imported:  # this rollback may take the import away, and the copy with it
        _drop_copy(root)
    say("OK", f"rolled back {name}: {', '.join(files)}")
    return 0


def _clone_command(args: list[str], apply: bool, yes: bool) -> int:
    """link <project> [--installer] | sync-workflow <project> [--installer] |
    local-entries <project> | unshared <project> | allow-reading <project> |
    migrate-links <project> [--apply [--yes]]; else the usage (exit 2)."""
    if args[:1] == ["migrate-links"] and len(args) == 2:
        return migrate_links(Path(args[1]).resolve(), apply, yes)
    installer = args[2:] == ["--installer"]
    if args[:1] == ["link"] and (len(args) == 2 or installer) and not (apply or yes):
        return link(Path(args[1]).resolve(), installer=installer)
    for_installer = {
        "local-entries": local_entries,
        "unshared": unshared,
        "allow-reading": allow_reading,
    }
    if len(args) == 2 and args[0] in for_installer and not (apply or yes):
        return for_installer[args[0]](Path(args[1]).resolve())
    if args[:1] == ["sync-workflow"] and (len(args) == 2 or installer) and not (apply or yes):
        root = Path(args[1]).resolve()
        return _install_copy(root) if installer else sync_workflow(root)
    print(__doc__, file=sys.stderr)
    return 2


def main(argv: list[str]) -> int:
    flags = {a for a in argv if a in ("--apply", "--yes")}
    args = [a for a in argv if a not in flags]
    apply, yes = "--apply" in flags, "--yes" in flags
    try:
        if len(args) == 2 and args[0] == "migrate":
            return migrate(Path(args[1]).resolve(), apply, yes)
        if len(args) == 2 and args[0] == "level":  # make check, section 8
            _check_changelog(Path(args[1]).resolve())
            _check_workflow(Path(args[1]).resolve())
            return check_level(Path(args[1]).resolve())
        if len(args) == 3 and args[0] == "register" and args[2] in _templates.SETS:
            return register(Path(args[1]).resolve(), args[2])
        if len(args) == 3 and args[0] == "rollback":
            return rollback(Path(args[1]).resolve(), args[2], apply, yes)
        return _clone_command(args, apply, yes)
    except MigrationError as exc:
        say("FAIL", f"refused: {exc}", sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
