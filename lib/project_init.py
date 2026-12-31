#!/usr/bin/env python3
"""`make project-init`: create the GitHub Project the plan is mirrored into, set its
Status field up for `make project-sync`, and write `[project]` into harness.toml.

Run by the human in a terminal (harness.toml is theirs). In this order:

  1. gh has the `project` scope (else [FAIL] with `gh auth refresh -s project`;
     nothing touched).
  2. harness.toml already has [project]: nothing is created (a team shares one
     Project), exit 0.
  3. Asks, Enter takes the default: the owner (the gh login), the title (the repo
     name), then a confirmation. --owner / --title / --yes skip the questions;
     without a terminal and without --yes it fails instead of hanging.
  4. Creates the Project (`gh project create`), or with --number takes an existing
     one (the resume after a failure half way: no second Project).
  5. Leaves its Status field with exactly the six options project-sync writes, with
     colors (GraphQL updateProjectV2Field; createProjectV2Field when the Project has
     no Status field), then reads it back to check.
  6. Appends [project] (owner, number) to harness.toml, last of all and atomically:
     the rest of the file, comments included, is left byte for byte.

A failure after the Project exists prints how to resume (`--number N`).

  project_init.py [--yes] [--owner LOGIN] [--title TITLE] [--number N]
                  [--timeout SECONDS] [-v]

Exit: 0 configured, already configured, or cancelled; 1 a failure; 2 usage (an
invalid owner or title, no terminal without --yes).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import tempfile
import tomllib
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _config
import project_sync
from _status import say

LOG = logging.getLogger("project_init")
Prompt = Callable[[str], str]

SCOPE = "project"
REFRESH = "gh auth refresh -s project"
STATUS = "Status"
SINGLE_SELECT_FIELD = "ProjectV2SingleSelectField"
# (name, color, description): the names are project_sync.STATUSES, in its order.
STATUS_OPTIONS = (
    ("Planned", "GRAY", "Nothing started yet"),
    ("In progress", "BLUE", "Started, not every subtask done"),
    ("In review", "YELLOW", "All done; the close gate or the PR is pending"),
    ("Done", "GREEN", "Closed, not merged yet"),
    ("Closed", "PURPLE", "Closed and merged"),
    ("Superseded", "RED", "No longer in the plan (a re-plan)"),
)
WANTED = [(name, color) for name, color, _ in STATUS_OPTIONS]
TITLE_MAX = 256
GIT_TIMEOUT = 10

READ_QUERY = """
query($owner: String!, $number: Int!) {
  repositoryOwner(login: $owner) {
    ... on ProjectV2Owner {
      projectV2(number: $number) {
        id
        items(first: 1) { totalCount }
        field(name: "Status") {
          __typename
          ... on ProjectV2SingleSelectField { id options { id name color } }
        }
      }
    }
  }
}
"""
# The options are constants (never user input): they go in the query as literals.
_OPTIONS = ", ".join(
    f"{{name: {json.dumps(n)}, color: {c}, description: {json.dumps(d)}}}"
    for n, c, d in STATUS_OPTIONS
)
UPDATE_STATUS = (
    "mutation($field: ID!) {\n"
    f"  updateProjectV2Field(input: {{fieldId: $field, singleSelectOptions: [{_OPTIONS}]}}) "
    "{ projectV2Field { ... on ProjectV2SingleSelectField { id } } }\n}"
)
CREATE_STATUS = (
    "mutation($project: ID!) {\n"
    "  createProjectV2Field(input: {projectId: $project, dataType: SINGLE_SELECT, "
    f'name: "{STATUS}", singleSelectOptions: [{_OPTIONS}]}}) '
    "{ projectV2Field { ... on ProjectV2SingleSelectField { id } } }\n}"
)


class InitError(Exception):
    """project-init cannot go on: the message says why (and what the human does)."""


class UsageError(InitError):
    """An invalid owner, title or invocation (exit 2)."""


# ── untrusted input ──────────────────────────────────────────────────────────


def check_owner(owner: str) -> str:
    if not _config.RE_LOGIN.fullmatch(owner):
        raise UsageError(f"invalid GitHub owner {project_sync.one_line(owner, 60)!r}")
    return owner


def check_title(title: str) -> str:
    """One line of printable text: no control, format or line/paragraph separators."""
    clean = title.strip()
    bad = any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in clean)
    if not clean or bad or len(clean) > TITLE_MAX:
        raise UsageError(f"invalid Project title (one line, 1-{TITLE_MAX} characters)")
    return clean


def repo_name(url: str) -> str | None:
    """The repository's name from a remote URL (https, ssh or scp-like), or None."""
    path = url.strip().rstrip("/")
    name = path.rsplit("/", 1)[-1].rsplit(":", 1)[-1].removesuffix(".git")
    return name or None


def default_title(root: Path) -> str:
    """The repository's name (origin), else the directory's; a usable title either way."""
    for name in (repo_name(_origin(root) or ""), root.name):
        if name and _valid_title(name):
            return name
    return "Plan"


def _valid_title(title: str) -> bool:
    try:
        check_title(title)
    except UsageError:
        return False
    return True


def _origin(root: Path) -> str | None:
    try:
        res = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            cwd=root,
            text=True,
            capture_output=True,
            check=False,
            timeout=GIT_TIMEOUT,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return res.stdout if res.returncode == 0 else None


def _clean(text: object) -> str:
    """gh's own words, one line, short, with anything shaped like a token redacted."""
    raw = project_sync.RE_SECRET.sub("[redacted]", str(text or ""))
    return project_sync.one_line(raw, project_sync.ERR_MAX) or "no message"


def _dig(data: object, *keys: str) -> object:
    for key in keys:
        data = data.get(key) if isinstance(data, dict) else None
    return data


def _json(text: str, where: str) -> Any:
    try:
        return json.loads(text)
    except ValueError as exc:
        raise InitError(f"{where}: unexpected answer (not JSON)") from exc


# ── gh, behind the injected runner ───────────────────────────────────────────


@dataclass(frozen=True)
class Project:
    owner: str
    number: int
    id: str
    items: int | None  # None: GitHub did not say (never read as 0)
    status_type: str | None  # the Status field's GraphQL type; None: no such field
    status_id: str
    options: list[tuple[str, str]]  # (name, color), in the Project's order

    @property
    def key(self) -> str:
        return f"{self.owner}/{self.number}"


class Gh:
    """Every call: a list of arguments (no shell), values as `--flag=value` (a value can
    never be read as a flag), the timeout."""

    def __init__(self, binary: str, runner: project_sync.Runner, timeout: float) -> None:
        self.binary, self.runner, self.timeout = binary, runner, timeout

    def _call(self, *args: str) -> str:
        verb = " ".join(a for a in args[:2] if not a.startswith("-"))
        try:
            res = self.runner([self.binary, *args], self.timeout)
        except subprocess.TimeoutExpired as exc:
            raise InitError(f"gh {verb} timed out after {self.timeout:g}s") from exc
        except OSError as exc:
            raise InitError(f"gh cannot run ({self.binary}): {exc}") from exc
        if res.returncode != 0:
            raise InitError(f"gh {verb} failed (exit {res.returncode}): {_clean(res.stderr)}")
        LOG.info("event=gh_call verb=%s", verb.replace(" ", "_"))
        return res.stdout

    def _graphql(self, query: str, *variables: str) -> dict[str, Any]:
        answer = _json(self._call("api", "graphql", "-f", f"query={query}", *variables), "gh api")
        errors = answer.get("errors") if isinstance(answer, dict) else None
        if errors:
            first = errors[0].get("message") if isinstance(errors[0], dict) else errors[0]
            raise InitError(f"GitHub answered with errors: {_clean(first)}")
        if not isinstance(answer, dict):
            raise InitError("gh api graphql: unexpected answer")
        return answer

    def user(self) -> tuple[str, frozenset[str] | None]:
        """(login, token scopes); scopes None when GitHub does not say (a fine-grained
        or app token: no X-OAuth-Scopes header)."""
        return parse_user(self._call("api", "--include", "user"))

    def create(self, owner: str, title: str) -> tuple[int, str]:
        out = self._call(
            "project", "create", f"--owner={owner}", f"--title={title}", "--format=json"
        )
        data = _json(out, "gh project create")
        number = data.get("number") if isinstance(data, dict) else None
        if not isinstance(number, int) or isinstance(number, bool) or number < 1:
            raise InitError("gh project create: unexpected answer (no Project number)")
        url = data.get("url")
        return number, project_sync.one_line(url, 200) if isinstance(url, str) else ""

    def project(self, owner: str, number: int) -> Project:
        answer = self._graphql(READ_QUERY, "-f", f"owner={owner}", "-F", f"number={number}")
        return parse_project(owner, number, answer)

    def update_status(self, field_id: str) -> None:
        self._graphql(UPDATE_STATUS, "-f", f"field={field_id}")

    def create_status(self, project_id: str) -> None:
        self._graphql(CREATE_STATUS, "-f", f"project={project_id}")


def parse_user(out: str) -> tuple[str, frozenset[str] | None]:
    """`gh api --include user`: the status line, headers, a blank line, the JSON body."""
    lines = out.replace("\r\n", "\n").split("\n")
    blank = lines.index("") if "" in lines else len(lines)
    scopes: frozenset[str] | None = None
    for line in lines[1:blank]:
        name, sep, value = line.partition(":")
        if sep and name.strip().casefold() == "x-oauth-scopes":
            scopes = frozenset(s.strip() for s in value.split(",") if s.strip())
    data = _json("\n".join(lines[blank + 1 :]), "gh api user")
    login = data.get("login") if isinstance(data, dict) else None
    if not isinstance(login, str) or not _config.RE_LOGIN.fullmatch(login):
        raise InitError("gh api user: unexpected answer (no login)")
    return login, scopes


def parse_project(owner: str, number: int, answer: dict[str, Any]) -> Project:
    node = _dig(answer, "data", "repositoryOwner", "projectV2")
    pid = _dig(node, "id")
    if (
        not isinstance(node, dict)
        or not isinstance(pid, str)
        or not project_sync.RE_NODE_ID.fullmatch(pid)
    ):
        raise InitError(
            f"Project {owner}/{number} not found or not readable (check the owner, the "
            f"number and that gh has the project scope: {REFRESH})"
        )
    items = _dig(node, "items", "totalCount")
    field = node.get("field")
    kind = _dig(field, "__typename")
    fid = _dig(field, "id")
    raw = _dig(field, "options")
    options = [
        (str(o.get("name")), str(o.get("color")))
        for o in (raw if isinstance(raw, list) else [])
        if isinstance(o, dict)
    ]
    return Project(
        owner,
        number,
        pid,
        items if isinstance(items, int) and not isinstance(items, bool) else None,
        kind if isinstance(kind, str) else None,
        fid if isinstance(fid, str) and project_sync.RE_NODE_ID.fullmatch(fid) else "",
        options,
    )


# ── the Status field ─────────────────────────────────────────────────────────


def ensure_status(gh: Gh, project: Project) -> None:
    """Status ends with exactly the six options, with their colors, or InitError."""
    if project.options == WANTED and project.status_type == SINGLE_SELECT_FIELD:
        say("OK", f"project-init: Project {project.key} Status already has the 6 options")
        return
    if not _change_status(gh, project):
        return
    fresh = gh.project(project.owner, project.number)
    if fresh.options != WANTED:
        got = _clean(", ".join(n for n, _ in fresh.options)) if fresh.options else "none"
        raise InitError(
            f"Project {project.key}: Status did not take the 6 options (it has: {got}); "
            f"set them by hand in the field's settings: {_names()}"
        )
    say("OK", f"project-init: Status set to {_names()}")


def _change_status(gh: Gh, project: Project) -> bool:
    """Creates or replaces the options; False when it is left as it is (with a WARN)."""
    if project.status_type is None:
        _write_status(gh.create_status, project.id, project.key)
        return True
    if project.status_type != SINGLE_SELECT_FIELD or not project.status_id:
        raise InitError(
            f'Project {project.key}: its field "{STATUS}" is not single select: rename it in '
            "the Project, then run again"
        )
    if project.items is None:
        raise InitError(
            f"Project {project.key}: GitHub did not say how many items it has, so its "
            f"Status options are left alone; set them by hand ({_names()}), then run again"
        )
    if project.items:
        names = {n.casefold() for n, _ in project.options}
        if all(n.casefold() in names for n, _ in WANTED):
            say(
                "WARN",
                f"project-init: Project {project.key} has items: Status kept as it is",
                sys.stderr,
            )
            return False
        raise InitError(
            f"Project {project.key} has {project.items} item(s): replacing the Status options "
            f"would clear their Status. Add the missing options by hand ({_names()}), then "
            "run again"
        )
    _write_status(gh.update_status, project.status_id, project.key)
    return True


def _write_status(call: Callable[[str], None], node_id: str, key: str) -> None:
    """One GraphQL write of the Status options; its failure says the manual way."""
    try:
        call(node_id)
    except InitError as exc:
        raise InitError(
            f"{exc}. Project {key}: if GitHub cannot change the Status options, set them "
            f"by hand in the field's settings ({_names()})"
        ) from exc


def _names() -> str:
    return ", ".join(f"{n} ({c.lower()})" for n, c in WANTED)


# ── harness.toml ─────────────────────────────────────────────────────────────


def _current(path: Path) -> str:
    """The file's text ("" when absent). Never through a link: os.replace would turn
    the link into a file, or a write would land outside the checkout."""
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise InitError(f"{path.name} is not a regular file (a link?): add [project] by hand")
    if not path.exists():
        return ""
    try:
        return path.read_bytes().decode("utf-8")  # CRLF kept: no newline translation
    except (OSError, UnicodeDecodeError) as exc:
        raise InitError(f"{path.name} is unreadable: {exc}") from exc


def _toml(text: str) -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except (ValueError, RecursionError) as exc:
        raise InitError(f"{_config.CONFIG_FILE} is not valid TOML: {exc}") from exc


def write_project(root: Path, owner: str, number: int) -> None:
    """Appends [project] at the end; everything before it stays byte for byte."""
    path = root / _config.CONFIG_FILE
    text = _current(path)
    if "project" in _toml(text):
        raise InitError(f"{_config.CONFIG_FILE} already has [project] (written meanwhile?)")
    eol = "\r\n" if "\r\n" in text else "\n"
    sep = "" if not text else (eol if text.endswith("\n") else eol * 2)
    block = ["[project]", f'owner = "{check_owner(owner)}"', f"number = {int(number)}", ""]
    new = text + sep + eol.join(block)
    if _toml(new).get("project") != {"owner": owner, "number": number}:
        raise InitError(f"{_config.CONFIG_FILE}: [project] would not read back: add it by hand")
    if _current(path) != text:  # changed while this ran: never overwrite that edit
        raise InitError(f"{_config.CONFIG_FILE} changed meanwhile: run again")
    _atomic(path, new)


def _atomic(path: Path, text: str) -> None:
    """A crash leaves the old file or the new one, never half of one."""
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# ── the run ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Choice:
    owner: str
    title: str
    number: int | None


def _ask(ask: Prompt, question: str, default: str) -> str:
    return ask(f"{question} [{default}]: ").strip() or default


def choose(args: argparse.Namespace, root: Path, login: str, ask: Prompt) -> Choice | None:
    """Owner, title and the go-ahead: flags first, then questions (Enter takes the
    default). None: the human said no."""
    owner = args.owner
    if owner is None:
        owner = login if args.yes else _ask(ask, "GitHub owner (user or org)", login)
    check_owner(owner)
    title = args.title
    if args.number is None and title is None:
        default = default_title(root)
        title = default if args.yes else _ask(ask, "Project title", default)
    title = check_title(title) if title is not None else ""
    if args.yes:
        return Choice(owner, title, args.number)
    what = (
        "Create the Project" if args.number is None else f"Configure Project {owner}/{args.number}"
    )
    answer = ask(f"{what} and write [project] into {_config.CONFIG_FILE}? [Y/n]: ")
    if answer.strip().casefold() not in ("", "y", "yes"):
        return None
    return Choice(owner, title, args.number)


def init(root: Path, args: argparse.Namespace, runner: project_sync.Runner, ask: Prompt) -> int:
    _toml(_current(root / _config.CONFIG_FILE))  # a file it could not append to: stop now
    cfg = _config.load(root)
    gh = Gh(cfg.gh, runner, float(args.timeout))
    login, scopes = gh.user()
    if scopes is None:
        say("WARN", "project-init: gh does not report its token scopes; going on", sys.stderr)
    elif SCOPE not in scopes:
        raise InitError(f"gh lacks the project scope: run `{REFRESH}`, then run this again")
    existing = _config.load_project(root)
    if existing is not None:
        print(
            f"project-init: {_config.CONFIG_FILE} already has [project] "
            f"({existing.owner}/{existing.number}): nothing created"
        )
        return 0
    choice = choose(args, root, login, ask)
    if choice is None:
        say("SKIP", "project-init: cancelled, nothing created")
        return 0
    number = choice.number
    if number is None:
        number, url = create(gh, choice.owner, choice.title)
        LOG.info("event=project_created owner=%s number=%d", choice.owner, number)
        say("OK", f"project-init: created Project {choice.owner}/{number} {url}".rstrip())
    return _resumable(root, gh, choice.owner, number)


def create(gh: Gh, owner: str, title: str) -> tuple[int, str]:
    """A failed create may still have made the Project (a timeout, a lost answer): the
    error says how to check and adopt it instead of creating a second one."""
    try:
        return gh.create(owner, title)
    except InitError as exc:
        raise InitError(
            f"{exc}. If the Project shows up anyway in {owner}'s Projects, configure it "
            'with make project-init PROJECT_INIT_FLAGS="--owner=... --number=<its number>" '
            "instead of running this again"
        ) from exc


def _resumable(root: Path, gh: Gh, owner: str, number: int) -> int:
    """Status, then harness.toml; a failure says how to resume on the same Project."""
    try:
        ensure_status(gh, gh.project(owner, number))
        write_project(root, owner, number)
    except (InitError, _config.ConfigError, OSError) as exc:
        say("FAIL", f"project-init: {exc}", sys.stderr)
        say(
            "FAIL",
            f"project-init: Project {owner}/{number} exists; once fixed, resume it with: "
            f'make project-init PROJECT_INIT_FLAGS="--owner={owner} --number={number}"',
            sys.stderr,
        )
        return 1
    say("OK", f"project-init: wrote [project] {owner}/{number} into {_config.CONFIG_FILE}")
    print("Next: commit harness.toml, then make project-sync (views: set them in the web)")
    return 0


def _guarded(root: Path, args: argparse.Namespace, runner: project_sync.Runner, ask: Prompt) -> int:
    try:
        return init(root, args, runner, ask)
    except UsageError as exc:
        say("FAIL", f"project-init: {exc}", sys.stderr)
        return 2
    except (InitError, _config.ConfigError, OSError) as exc:
        say("FAIL", f"project-init: {exc}", sys.stderr)
        return 1
    except EOFError:
        say("FAIL", "project-init: no answer (end of input): nothing created", sys.stderr)
        return 1


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise ValueError(text)
    return value


def _timeout(text: str) -> int:
    value = int(text)
    if not 1 <= value <= _config.PROJECT_TIMEOUT_MAX:
        raise ValueError(text)
    return value


def _args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="project_init.py", description="make project-init")
    ap.add_argument("--yes", action="store_true", help="ask nothing: take the defaults")
    ap.add_argument("--owner", help="the user or organization (default: the gh login)")
    ap.add_argument("--title", help="the Project's title (default: the repository name)")
    ap.add_argument(
        "--number", type=_positive, help="configure this existing Project instead of creating one"
    )
    ap.add_argument(
        "--timeout",
        type=_timeout,
        default=_config.DEFAULT_PROJECT_TIMEOUT,
        help=f"seconds per gh call (1-{_config.PROJECT_TIMEOUT_MAX})",
    )
    ap.add_argument("-v", "--verbose", action="store_true", help="log every gh call")
    return ap.parse_args(argv)


def _logging(verbose: bool) -> None:
    if not LOG.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter("project-init level=%(levelname)s %(message)s"))
        LOG.addHandler(handler)
        LOG.propagate = False
    LOG.setLevel(logging.INFO if verbose else logging.WARNING)


def main(
    argv: list[str],
    runner: project_sync.Runner | None = None,
    prompt: Prompt | None = None,
    interactive: bool | None = None,
) -> int:
    args = _args(argv)
    _logging(args.verbose)
    tty = sys.stdin.isatty() if interactive is None else interactive
    if not args.yes and not tty:
        say(
            "FAIL",
            "project-init: no terminal to ask in: pass --yes (with --owner/--title to "
            "change the defaults)",
            sys.stderr,
        )
        return 2
    return _guarded(Path.cwd(), args, runner or project_sync.subprocess_runner, prompt or input)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
