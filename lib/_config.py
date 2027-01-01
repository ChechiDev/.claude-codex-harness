#!/usr/bin/env python3
"""Project config: harness.toml at the project root. Human-owned; Claude never edits it.

  [scope]
  src_dirs = ["app", "scripts"]          production-code dirs (default: any src/ or include/)

  [git]
  branch = "feature/{ticket}-{slug}"     task branch (default: feat/{task}-{slug})
  commit_prefix = "{ticket} "            prefix of the close commit subject (default: none)
  setup_branch = "chore/project-setup"   branch that must reach main before the first subtask
  auto_pr = true                         push and open the task PR when its last subtask closes
  pr_template = ".github/pr.md"          PR body template (default: the harness's pr_template.md)

  [review]
  max_rounds = 3                         consecutive CHANGES_REQUESTED rounds of one gate on
                                         one id before the gate stops and needs the human
                                         (default 3; 0 = no cap). No env override, by design.
  max_attempts = 3                       failed attempts in a row (no verdict, commit or PR:
                                         a red check, a crash, a failed push) of one step on
                                         one id before the step stops and needs the human
                                         (issue #46; default 3; 0 = no cap). No env override.

  [review.risk.high]                     review policy by a subtask spec's `- risk:` (low |
  codex_effort = "xhigh"                 medium | high) and `- surfaces:` (issue #44):
  checklists = ["high-risk"]             effort low | medium | high | xhigh of its plan and
  [review.surfaces.security]             code gates (never below the reviewer role's own) and
  codex_effort = "xhigh"                 extra checklists (codex/checklist-<name>.md).
  checklists = ["security"]              Built-in rules (high, security, data, migrations)
  paths = ["src/app/auth/**"]            merge per field with these; a surface's `paths`
                                         (globs as high_risk_paths) add it to any subtask
                                         whose files: match. Unknown keys fail closed.

  [codex]
  mode = "auto"                          auto (runs codex) | manual (prints the command)
  sandbox = "workspace-write"            workspace-write | read-only | danger-full-access
  network = false                        allow network inside workspace-write

  [pr]
  auto = true                            false: no push/PR at the last close (with [git] auto_pr)
  gh = "gh"                              the GitHub CLI the gates use

  [parallel]                             two lines in one repository (_parallel.py, opt-in)
  tests = "shared"                       shared (default) | isolated (testcontainers, DB and
                                         ports per worktree): only isolated tests let both
                                         lines run on one machine. Unknown keys fail closed.

  [sessions]                             parallel Claude sessions (harness/session_launch.sh)
  model = "sonnet"                       model of a session that executes a task/subtask
  effort = "medium"                      its effort: low | medium | high | xhigh | max
  high_risk_paths = ["migrations/**"]    project-relative globs (* within a dir, ** across);
                                         only * ? ** (no [..] {..}); default none. They rate
                                         the review gates and name the risk at launch.
                                         Unknown keys fail closed, so a typo
                                         cannot silently drop the rating.
                                         high_risk_model / high_risk_effort are obsolete:
                                         accepted and ignored (the launcher warns).

  [[areas]]                              Areas of the plan (GitHub Project mirror), in order:
  name = "Input"                         a task's Area is the one whose `paths` gather most
  paths = ["src/parser/**"]              of its subtasks' files: (tests/ ignored; a tie goes
                                         to the first Area listed; no match = General).
                                         Globs as high_risk_paths. Unknown keys, an empty
                                         list, a duplicate or reserved name fail closed.
                                         Without [[areas]] nothing changes (opt-in).

  [standards]                            coding standards the project chooses (_standards.py):
  packs = ["typescript", "react"]        names of the toolkit's packs/index.toml. An unknown
                                         name is a WARN of `make check`; an unknown key or
                                         a value that is not a list of strings, a FAIL.
                                         Without [standards] nothing changes (opt-in).

  [checks]                               what Codex checks in this project (_checks.py):
  use = ["contract", "fuzz"]             names of the toolkit's codex/checks/index.toml, on
                                         top of its base ones, which apply without listing
                                         them and without this section.
  off = ["lint"]                         base checks the human takes away.
  [checks.not_applicable]                points of a check that make no sense here, each
  "stability.timeouts" = "no network"    with its reason: "<check>.<point>", in quotes. An
                                         unknown name is a WARN of `make check`; an unknown
                                         key, a wrong type or an empty reason, a FAIL.

  [project]                              GitHub Project mirror (`make project-sync`, opt-in):
  owner = "acme"                         the Project's owner (user or org login)
  number = 7                             the Project's number (github.com/.../projects/7)
  timeout = 30                           seconds per gh call (1-600, default 30). Unknown
                                         keys fail closed. Without [project] the sync is a
                                         no-op. gh is the [pr] gh above.

The gates ignore the old HARNESS_CODEX_* / HARNESS_GH / HARNESS_AUTO_PR environment
overrides (issue #90): these values live here, where Claude cannot change them.

Placeholders: {task} (1.1), {slug} (the task title in kebab-case), {ticket} (the
task's `- ticket:` line in its phase file). Every section and key is optional; a
project without the file behaves exactly like one with no [git] section.
"""

from __future__ import annotations

import re
import string
import sys
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

CONFIG_FILE = "harness.toml"
DEFAULT_BRANCH = "feat/{task}-{slug}"
DEFAULT_SETUP_BRANCH = "chore/project-setup"
DEFAULT_MAX_ROUNDS = 3
DEFAULT_MAX_ATTEMPTS = 3
CODEX_MODES = ("auto", "manual")
CODEX_SANDBOXES = ("workspace-write", "read-only", "danger-full-access")
PLACEHOLDERS = frozenset({"task", "slug", "ticket"})
# What a rendered branch may contain: a conservative subset of git ref names.
RE_BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
RE_TICKET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
# A model alias or id (sonnet, claude-opus-5-5, opus[1m]): no spaces, no leading dash.
RE_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9]+\])?$")
PARALLEL_TESTS = ("shared", "isolated")  # [parallel] tests; the first is the default
SESSION_EFFORTS = ("low", "medium", "high", "xhigh", "max")
SESSION_KEYS = frozenset({"model", "effort", "high_risk_paths"})
# No automatic escalation anymore: still accepted, so existing files keep loading.
OBSOLETE_SESSION_KEYS = frozenset({"high_risk_model", "high_risk_effort"})
# Review policy by risk and surface (issue #44).
RISKS = ("low", "medium", "high")
CODEX_EFFORTS = ("low", "medium", "high", "xhigh")
RE_RULE_NAME = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
RULE_KEYS = frozenset({"codex_effort", "checklists"})
SURFACE_KEYS = RULE_KEYS | {"paths"}
# Areas of the plan (GitHub Project mirror): the name of a task with no matching file.
GENERAL = "General"
AREA_KEYS = frozenset({"name", "paths"})
AREA_NAME_MAX = 50
STANDARDS_KEYS = frozenset({"packs"})
CHECKS_KEYS = frozenset({"use", "off", "not_applicable"})
# GitHub Project mirror: a user or organization login, and the per-call gh timeout.
RE_LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
PROJECT_KEYS = frozenset({"owner", "number", "timeout"})
DEFAULT_PROJECT_TIMEOUT = 30
PROJECT_TIMEOUT_MAX = 600


class ConfigError(Exception):
    """harness.toml exists but cannot be trusted: the harness fails closed."""


class AreasError(ConfigError):
    """The [[areas]] of harness.toml are invalid (the rest of the file may be fine)."""


class StandardsError(ConfigError):
    """The [standards] of harness.toml is invalid (the rest of the file may be fine)."""


class ChecksError(ConfigError):
    """The [checks] of harness.toml is invalid (the rest of the file may be fine)."""


@dataclass(frozen=True)
class ReviewRule:
    """What one risk level or surface adds to a subtask's review (issue #44)."""

    effort: str = ""  # "" = the reviewer role's own effort
    checklists: tuple[str, ...] = ()  # codex/checklist-<name>.md
    paths: tuple[str, ...] = ()  # surfaces only: files: matching one add the surface


DEFAULT_RISK_RULES: dict[str, ReviewRule] = {
    "low": ReviewRule(),
    "medium": ReviewRule(),
    "high": ReviewRule("xhigh", ("high-risk",)),
}
DEFAULT_SURFACE_RULES: dict[str, ReviewRule] = {
    "security": ReviewRule("xhigh", ("security",)),
    "data": ReviewRule("", ("data",)),
    "migrations": ReviewRule("xhigh", ("migrations",)),
}


@dataclass(frozen=True)
class Area:
    """One Area of the plan: its name and the project-relative globs it owns."""

    name: str
    paths: tuple[str, ...]


@dataclass(frozen=True)
class ChecksChoice:
    """[checks], as written: _checks.py knows which names exist."""

    use: tuple[str, ...] = ()
    off: tuple[str, ...] = ()
    not_applicable: dict[str, str] = field(default_factory=dict)  # "<check>.<point>": reason


@dataclass(frozen=True)
class ProjectConfig:
    """[project]: the GitHub Project the plan is mirrored into (`make project-sync`)."""

    owner: str
    number: int
    timeout: int = DEFAULT_PROJECT_TIMEOUT
    gh: str = "gh"


@dataclass(frozen=True)
class Config:
    src_dirs: tuple[str, ...] | None = None
    branch: str = DEFAULT_BRANCH
    commit_prefix: str = ""
    setup_branch: str = DEFAULT_SETUP_BRANCH
    auto_pr: bool = True
    pr_template: str = ""  # empty: the harness's default template
    git_configured: bool = False  # a [git] section: the task branch is enforced
    max_rounds: int = DEFAULT_MAX_ROUNDS  # review round cap per gate and id; 0 = off
    max_attempts: int = DEFAULT_MAX_ATTEMPTS  # failed-attempt budget per step and id; 0 = off
    codex_mode: str = "auto"
    codex_sandbox: str = "workspace-write"
    codex_network: bool = False
    gh: str = "gh"
    session_model: str = "sonnet"
    session_effort: str = "medium"
    session_high_risk_paths: tuple[str, ...] = ()
    session_obsolete_keys: tuple[str, ...] = ()  # present in [sessions], ignored
    review_risk: dict[str, ReviewRule] = field(default_factory=lambda: dict(DEFAULT_RISK_RULES))
    review_surfaces: dict[str, ReviewRule] = field(
        default_factory=lambda: dict(DEFAULT_SURFACE_RULES)
    )
    areas: tuple[Area, ...] = ()  # [[areas]], in order; () = off
    parallel_tests: str = "shared"  # isolated: both lines of a pair may share a machine

    @property
    def needs_ticket(self) -> bool:
        return "{ticket}" in self.branch or "{ticket}" in self.commit_prefix


def slugify(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def issue_slug(title: str) -> str:
    """The slug of an issue's branch and header file (a title with no letter or digit
    still gets a valid one). The single source for _harness and _issue."""
    return slugify(title) or "issue"


def render(pattern: str, task: str, title: str, ticket: str) -> str:
    return pattern.format(task=task, slug=slugify(title), ticket=ticket)


def valid_branch(name: str) -> bool:
    return bool(RE_BRANCH.match(name)) and ".." not in name and not name.endswith((".", "/"))


def _placeholders(pattern: str, key: str) -> None:
    try:
        names = {field for _, field, _, _ in string.Formatter().parse(pattern) if field is not None}
    except ValueError as exc:
        raise ConfigError(f"{CONFIG_FILE}: [git] {key} is not a valid pattern: {exc}") from exc
    unknown = names - PLACEHOLDERS
    if unknown:
        raise ConfigError(f"{CONFIG_FILE}: [git] {key} uses unknown {sorted(unknown)}")


def _string(section: dict[str, Any], key: str, default: str) -> str:
    value = section.get(key, default)
    if not isinstance(value, str):
        raise ConfigError(f"{CONFIG_FILE}: [git] {key} must be a string")
    return value


def _pr(section: dict[str, Any]) -> dict[str, Any]:
    auto_pr = section.get("auto_pr", True)
    if not isinstance(auto_pr, bool):
        raise ConfigError(f"{CONFIG_FILE}: [git] auto_pr must be true or false")
    return {"auto_pr": auto_pr, "pr_template": _string(section, "pr_template", "")}


def _git(section: dict[str, Any]) -> dict[str, str]:
    branch = _string(section, "branch", DEFAULT_BRANCH)
    prefix = _string(section, "commit_prefix", "")
    setup = _string(section, "setup_branch", DEFAULT_SETUP_BRANCH)
    _placeholders(branch, "branch")
    _placeholders(prefix, "commit_prefix")
    if not valid_branch(render(branch, "1.1", "sample task", "T-1")):
        raise ConfigError(f"{CONFIG_FILE}: [git] branch does not render a valid branch name")
    if "\n" in prefix or "\r" in prefix:
        raise ConfigError(f"{CONFIG_FILE}: [git] commit_prefix must be one line")
    if not valid_branch(setup):
        raise ConfigError(f"{CONFIG_FILE}: [git] setup_branch is not a valid branch name")
    return {"branch": branch, "commit_prefix": prefix, "setup_branch": setup}


def _src_dirs(section: dict[str, Any]) -> tuple[str, ...] | None:
    dirs = section.get("src_dirs")
    if dirs is None:
        return None
    if (
        not isinstance(dirs, list)
        or not dirs
        or not all(isinstance(d, str) and d.strip("/") for d in dirs)
    ):
        raise ConfigError(f"{CONFIG_FILE}: [scope] src_dirs must be a non-empty list of dirs")
    return tuple("/".join(p for p in Path(d.strip("/")).parts if p != ".") for d in dirs)


def _count(section: dict[str, Any], key: str, default: int) -> int:
    value = section.get(key, default)
    # bool is an int subclass: `max_rounds = true` is a mistake, not 1.
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ConfigError(f"{CONFIG_FILE}: [review] {key} must be an integer >= 0")
    return value


def _max_rounds(section: dict[str, Any]) -> int:
    return _count(section, "max_rounds", DEFAULT_MAX_ROUNDS)


def _choice(section: dict[str, Any], name: str, key: str, allowed: tuple[str, ...]) -> str:
    value = section.get(key, allowed[0])
    if value not in allowed:
        raise ConfigError(f"{CONFIG_FILE}: [{name}] {key} must be one of {', '.join(allowed)}")
    return str(value)


def _flag(section: dict[str, Any], name: str, key: str, default: bool) -> bool:
    value = section.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{CONFIG_FILE}: [{name}] {key} must be true or false")
    return value


def _codex(section: dict[str, Any]) -> dict[str, Any]:
    return {
        "codex_mode": _choice(section, "codex", "mode", CODEX_MODES),
        "codex_sandbox": _choice(section, "codex", "sandbox", CODEX_SANDBOXES),
        "codex_network": _flag(section, "codex", "network", False),
    }


def _parallel(section: dict[str, Any]) -> dict[str, Any]:
    unknown = set(section) - {"tests"}
    if unknown:
        raise ConfigError(f"{CONFIG_FILE}: [parallel] unknown key(s) {sorted(unknown)}")
    return {"parallel_tests": _choice(section, "parallel", "tests", PARALLEL_TESTS)}


def _gh(section: dict[str, Any]) -> str:
    gh = section.get("gh", "gh")
    if not isinstance(gh, str) or not gh or any(c in gh for c in "\t\n\r\0"):
        raise ConfigError(f"{CONFIG_FILE}: [pr] gh must be a non-empty one-line path")
    return gh


def _session_model(section: dict[str, Any], key: str, default: str) -> str:
    value = section.get(key, default)
    if not isinstance(value, str) or len(value) > 100 or not RE_MODEL.fullmatch(value):
        raise ConfigError(f"{CONFIG_FILE}: [sessions] {key} must be a model alias or id")
    return value


def _session_effort(section: dict[str, Any], key: str, default: str) -> str:
    value = section.get(key, default)
    if value not in SESSION_EFFORTS:
        raise ConfigError(
            f"{CONFIG_FILE}: [sessions] {key} must be one of {', '.join(SESSION_EFFORTS)}"
        )
    return str(value)


def _risk_glob(glob: object) -> str | None:
    """The glob without `.` segments, or None if invalid. Only `*`, `?` and `**` are
    glob syntax: `[...]`/`{...}` would match literally, so they are refused."""
    if not isinstance(glob, str) or glob.startswith("/"):
        return None
    if any(c in "\\[]{}" or unicodedata.category(c).startswith("C") for c in glob):
        return None
    parts = [p for p in glob.split("/") if p not in ("", ".")]
    return "/".join(parts) if parts and ".." not in parts else None


def _sessions(section: dict[str, Any]) -> dict[str, Any]:
    unknown = set(section) - SESSION_KEYS - OBSOLETE_SESSION_KEYS
    if unknown:
        raise ConfigError(f"{CONFIG_FILE}: [sessions] unknown key(s) {sorted(unknown)}")
    raw = section.get("high_risk_paths", [])
    paths = [_risk_glob(g) for g in raw] if isinstance(raw, list) else [None]
    if None in paths:
        raise ConfigError(
            f"{CONFIG_FILE}: [sessions] high_risk_paths must be a list of project-relative "
            "globs (* ? ** only)"
        )
    return {
        "session_model": _session_model(section, "model", "sonnet"),
        "session_effort": _session_effort(section, "effort", "medium"),
        "session_high_risk_paths": tuple(p for p in paths if p is not None),
        "session_obsolete_keys": tuple(sorted(OBSOLETE_SESSION_KEYS & set(section))),
    }


def _rule(table: object, where: str, keys: frozenset[str], base: ReviewRule) -> ReviewRule:
    """One [review.risk.<level>] / [review.surfaces.<name>] table merged over `base`."""
    if not isinstance(table, dict):
        raise ConfigError(f"{CONFIG_FILE}: [{where}] must be a table")
    unknown = set(table) - keys
    if unknown:
        raise ConfigError(f"{CONFIG_FILE}: [{where}] unknown key(s) {sorted(unknown)}")
    effort = table.get("codex_effort", base.effort)
    if "codex_effort" in table and effort not in CODEX_EFFORTS:
        raise ConfigError(
            f"{CONFIG_FILE}: [{where}] codex_effort must be one of {', '.join(CODEX_EFFORTS)}"
        )
    checklists = table.get("checklists", list(base.checklists))
    if not isinstance(checklists, list) or not all(
        isinstance(c, str) and RE_RULE_NAME.fullmatch(c) for c in checklists
    ):
        raise ConfigError(
            f"{CONFIG_FILE}: [{where}] checklists must be a list of names "
            "(codex/checklist-<name>.md: a-z, 0-9, -)"
        )
    raw = table.get("paths", list(base.paths))
    paths = [_risk_glob(g) for g in raw] if isinstance(raw, list) else [None]
    if None in paths:
        raise ConfigError(
            f"{CONFIG_FILE}: [{where}] paths must be a list of project-relative globs (* ? ** only)"
        )
    return ReviewRule(
        str(effort),
        tuple(dict.fromkeys(checklists)),
        tuple(p for p in paths if p is not None),
    )


def _rules(
    review: dict[str, Any], name: str, defaults: dict[str, ReviewRule], keys: frozenset[str]
) -> dict[str, ReviewRule]:
    tables = review.get(name, {})
    if not isinstance(tables, dict):
        raise ConfigError(f"{CONFIG_FILE}: [review.{name}] must be a table of tables")
    rules = dict(defaults)
    for key, table in tables.items():
        allowed = key in RISKS if name == "risk" else bool(RE_RULE_NAME.fullmatch(key))
        if not allowed:
            what = f"one of {', '.join(RISKS)}" if name == "risk" else "a name (a-z, 0-9, -)"
            raise ConfigError(f"{CONFIG_FILE}: [review.{name}.{key}]: the key must be {what}")
        rules[key] = _rule(table, f"review.{name}.{key}", keys, rules.get(key, ReviewRule()))
    return rules


def _review_rules(review: dict[str, Any]) -> dict[str, Any]:
    return {
        "review_risk": _rules(review, "risk", DEFAULT_RISK_RULES, RULE_KEYS),
        "review_surfaces": _rules(review, "surfaces", DEFAULT_SURFACE_RULES, SURFACE_KEYS),
    }


def _area_name(table: dict[str, Any], seen: set[str]) -> str:
    name = table.get("name")
    if (
        not isinstance(name, str)
        or not name.strip()
        or name != name.strip()
        or len(name) > AREA_NAME_MAX
        or any(unicodedata.category(c)[0] == "C" or c in "\u2028\u2029" for c in name)
    ):
        raise AreasError(
            f"{CONFIG_FILE}: [[areas]] name must be a one-line string of 1-{AREA_NAME_MAX} "
            "characters, without surrounding spaces"
        )
    key = _area_key(name)
    if key == _area_key(GENERAL):
        raise AreasError(f"{CONFIG_FILE}: [[areas]] name {name!r} is reserved")
    if key in seen:
        raise AreasError(f"{CONFIG_FILE}: [[areas]] duplicate area name {name!r}")
    seen.add(key)
    return name


def _area_key(name: str) -> str:
    """Two names are one Area when they print as the same upper-case label in
    `make status` or match ignoring case."""
    return name.upper().casefold()


def _area(table: object, seen: set[str]) -> Area:
    if not isinstance(table, dict):
        raise AreasError(f"{CONFIG_FILE}: [[areas]] must be an array of tables")
    unknown = set(table) - AREA_KEYS
    if unknown:
        raise AreasError(f"{CONFIG_FILE}: [[areas]] unknown key(s) {sorted(unknown)}")
    name = _area_name(table, seen)
    raw = table.get("paths")
    paths = [_risk_glob(g) for g in raw] if isinstance(raw, list) and raw else [None]
    if None in paths:
        raise AreasError(
            f"{CONFIG_FILE}: [[areas]] {name}: paths must be a non-empty list of "
            "project-relative globs (* ? ** only)"
        )
    return Area(name, tuple(p for p in paths if p is not None))


def _areas(data: dict[str, Any]) -> tuple[Area, ...]:
    if "areas" not in data:
        return ()
    tables = data["areas"]
    if not isinstance(tables, list):
        raise AreasError(f"{CONFIG_FILE}: [[areas]] must be an array of tables")
    if not tables:
        raise AreasError(f"{CONFIG_FILE}: [[areas]] must list at least one area")
    seen: set[str] = set()
    return tuple(_area(table, seen) for table in tables)


def _section(data: dict[str, Any], name: str) -> dict[str, Any] | None:
    section = data.get(name)
    if section is None:
        return None
    if not isinstance(section, dict):
        raise ConfigError(f"{CONFIG_FILE}: [{name}] must be a table")
    return section


def _data(root: Path) -> dict[str, Any] | None:
    """The parsed file, or None when it is absent. Raises ConfigError."""
    path = root / CONFIG_FILE
    if not _is_file(path):
        return None
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    # TOMLDecodeError, UnicodeDecodeError, int limits; deep nesting: RecursionError
    except (OSError, ValueError, RecursionError) as exc:
        raise ConfigError(f"{CONFIG_FILE} is unreadable: {exc}") from exc


def _is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError as exc:  # e.g. a link into a directory the caller cannot traverse
        raise ConfigError(f"{CONFIG_FILE} cannot be checked: {exc}") from exc


def _not_a_file(path: Path) -> bool:
    """Something is there (a dangling link, a directory) but no regular file."""
    try:
        return (path.exists() or path.is_symlink()) and not path.is_file()
    except OSError as exc:  # e.g. a link into a directory the caller cannot traverse
        raise ConfigError(f"{CONFIG_FILE} cannot be checked: {exc}") from exc


def load_areas(root: Path) -> tuple[Area, ...]:
    """Only the [[areas]] of the project (() without them): a reader of the plan's
    Areas does not fail on another section. Raises AreasError for invalid [[areas]],
    ConfigError for a file that cannot be read (a dangling link or a directory there
    is not an absent file: it fails closed)."""
    if _not_a_file(root / CONFIG_FILE):
        raise ConfigError(f"{CONFIG_FILE} is not a readable file")
    data = _data(root)
    return () if data is None else _areas(data)


def load_standards(root: Path) -> tuple[str, ...] | None:
    """The [standards] packs of the project, in order and as written (_standards.py knows
    which ones exist), or None without the section. The only reader of the section: not
    part of `load`, so a mistake in it does not stop the hooks. Raises StandardsError for
    an invalid section, ConfigError for a file that cannot be read."""
    if _not_a_file(root / CONFIG_FILE):
        raise ConfigError(f"{CONFIG_FILE} is not a readable file")
    data = _data(root)
    if data is None or "standards" not in data:
        return None
    section = data["standards"]
    if not isinstance(section, dict):
        raise StandardsError(f"{CONFIG_FILE}: [standards] must be a table")
    unknown = set(section) - STANDARDS_KEYS
    if unknown:
        raise StandardsError(f"{CONFIG_FILE}: [standards] unknown key(s) {sorted(unknown)}")
    packs = section.get("packs", [])
    if not isinstance(packs, list) or not all(isinstance(name, str) for name in packs):
        raise StandardsError(f"{CONFIG_FILE}: [standards] packs must be a list of pack names")
    return tuple(dict.fromkeys(packs))


def load_checks(root: Path) -> ChecksChoice | None:
    """The [checks] of the project, or None without the section. The only reader of the
    section and, as `load_standards`, not part of `load`. Raises ChecksError for an invalid
    section, ConfigError for a file that cannot be read."""
    if _not_a_file(root / CONFIG_FILE):
        raise ConfigError(f"{CONFIG_FILE} is not a readable file")
    data = _data(root)
    if data is None or "checks" not in data:
        return None
    section = data["checks"]
    if not isinstance(section, dict):
        raise ChecksError(f"{CONFIG_FILE}: [checks] must be a table")
    unknown = set(section) - CHECKS_KEYS
    if unknown:
        raise ChecksError(f"{CONFIG_FILE}: [checks] unknown key(s) {sorted(unknown)}")
    use, off = _check_names(section, "use"), _check_names(section, "off")
    if both := [name for name in use if name in off]:
        raise ChecksError(f"{CONFIG_FILE}: [checks] both in use and in off: {both[0]!r}")
    return ChecksChoice(use, off, _not_applicable(section.get("not_applicable", {})))


def _check_names(section: dict[str, Any], key: str) -> tuple[str, ...]:
    names = section.get(key, [])
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise ChecksError(f"{CONFIG_FILE}: [checks] {key} must be a list of check names")
    return tuple(dict.fromkeys(names))


def _not_applicable(table: object) -> dict[str, str]:
    where = f"{CONFIG_FILE}: [checks.not_applicable]"
    if not isinstance(table, dict):
        raise ChecksError(f"{CONFIG_FILE}: [checks] not_applicable must be a table")
    for key, reason in table.items():
        if "." not in key and isinstance(reason, dict):  # stability.timeouts = …, unquoted
            raise ChecksError(f'{where} {key!r}: write the name in quotes, "<check>.<point>"')
        if key.count(".") != 1 or not all(key.split(".")):
            raise ChecksError(f'{where} {key!r} must be "<check>.<point>"')
        if not isinstance(reason, str) or not reason.strip() or not reason.isprintable():
            raise ChecksError(f"{where} {key!r}: say the reason, in one line of text")
    return dict(table)


def _positive(section: dict[str, Any], key: str, top: int, default: int | None) -> int:
    value = section.get(key, default)
    # bool is an int subclass: `number = true` is a mistake, not 1.
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= top:
        raise ConfigError(f"{CONFIG_FILE}: [project] {key} must be an integer from 1 to {top}")
    return value


def _project(section: dict[str, Any], gh: str) -> ProjectConfig:
    unknown = set(section) - PROJECT_KEYS
    if unknown:
        raise ConfigError(f"{CONFIG_FILE}: [project] unknown key(s) {sorted(unknown)}")
    owner = section.get("owner")
    if not isinstance(owner, str) or not RE_LOGIN.fullmatch(owner):
        raise ConfigError(f"{CONFIG_FILE}: [project] owner must be a GitHub user or org login")
    return ProjectConfig(
        owner=owner,
        number=_positive(section, "number", 10**9, None),
        timeout=_positive(section, "timeout", PROJECT_TIMEOUT_MAX, DEFAULT_PROJECT_TIMEOUT),
        gh=gh,
    )


def load_project(root: Path) -> ProjectConfig | None:
    """Only [project] (and the [pr] gh it calls), or None without it: the mirror is
    opt-in. Raises ConfigError for an invalid section or a file that cannot be read."""
    if _not_a_file(root / CONFIG_FILE):
        raise ConfigError(f"{CONFIG_FILE} is not a readable file")
    data = _data(root)
    if data is None or "project" not in data:
        return None
    section = data["project"]
    if not isinstance(section, dict):
        raise ConfigError(f"{CONFIG_FILE}: [project] must be a table")
    return _project(section, _gh(_section(data, "pr") or {}))


def load(root: Path) -> Config:
    """The project's config; defaults when the file is absent. Raises ConfigError."""
    data = _data(root)
    if data is None:
        return Config()
    scope = _section(data, "scope") or {}
    git = _section(data, "git")
    git_values: dict[str, Any] = {} if git is None else {**_git(git), **_pr(git)}
    review = _section(data, "review") or {}
    pr = _section(data, "pr") or {}
    if not _flag(pr, "pr", "auto", True):
        git_values["auto_pr"] = False
    return Config(
        src_dirs=_src_dirs(scope),
        git_configured=git is not None,
        max_rounds=_max_rounds(review),
        max_attempts=_count(review, "max_attempts", DEFAULT_MAX_ATTEMPTS),
        **_review_rules(review),
        gh=_gh(pr),
        **_codex(_section(data, "codex") or {}),
        **_sessions(_section(data, "sessions") or {}),
        areas=_areas(data),
        **_parallel(_section(data, "parallel") or {}),
        **git_values,
    )


def control(root: Path) -> str:
    """The gate controls, one tab-separated line for review_with_codex.sh:
    mode, sandbox, network (0/1), auto PR (0/1), gh."""
    cfg = load(root)
    fields = (
        cfg.codex_mode,
        cfg.codex_sandbox,
        str(int(cfg.codex_network)),
        str(int(cfg.auto_pr)),
        cfg.gh,
    )
    return "\t".join(fields)


def main(argv: list[str]) -> int:
    if argv != ["control"]:
        print("usage: _config.py control", file=sys.stderr)
        return 2
    try:
        print(control(Path.cwd()))
    except ConfigError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
