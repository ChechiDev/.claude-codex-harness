"""The text of a GitHub Project card (`make project-sync`): what a task or a subtask is,
told to whoever opens the Project, from what the repository already holds. No model
runs here (0 tokens), and nothing is asked to GitHub.

  What it does     `- plain:` of the spec (a task: of its section in the phase file):
                   everyday words written by claude-planner. Without it (older specs,
                   sealed: never edited for this): the first paragraph of `## Description`
                   (a task: its `goal:`)
  Done when        `- done_when:`; without it, the acceptance criteria
  How to try it    `- try_it:`; without it, the acceptance tests. A Python project: the
                   exact `uv run pytest` command of those tests, under `- try_it:`
  Files            `files:`, each with its link (a task: every subtask's)
  Depends on / Unblocks   `depends:`, both ways (a task: through its subtasks)
  How it went      progress/review_history/: how often Codex asked for changes, and why
  Links            the close commit, the PR, the reference doc
  Layer, Risk      the plan's layer, the rating its gates use
  Changelog        the task's fragment, the subtask's declaration (once activated)

Links go to the web address of `origin`, pinned to the close commit (the same address
from every clone, whatever moves later), and only once origin has that commit: until
then a link would be a 404 and the plain path or nothing is shown. Everything read is
untrusted text: one line, escaped, capped, @mentions neutralized.
"""

from __future__ import annotations

import re
import shlex
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import SplitResult, quote, urlsplit

import _changelog
import _config
import _review_risk
import sync_plan

Item = dict[str, Any]
TITLE_MAX = 256
TEXT_MAX = 1000  # one field of the card
REASON_MAX = 200
LIST_MAX = 30  # files, criteria
REJECTIONS_MAX = 5  # the latest ones, each with its reason
PYTEST = "uv run pytest "
FILES_COMMAND_MAX = 4 * TEXT_MAX  # the command that runs whole files, when names do not fit
TOO_LONG = "The test names are too long for one command, so it runs their whole files."
UNWRITABLE = "A test name cannot be written in a command, so it runs the whole files."
WHAT = "**What it does**"
DEPENDS = "**Depends on:** "  # every card has it (one from before this text does not)
UNBLOCKS, LINKS, CHANGELOG = "**Unblocks:** ", "**Links:** ", "**Changelog:** "
# What two up-to-date clones may tell differently about a finished card (one's branch
# plans more work on top of it, has fetched less, or has not merged the last release).
VOLATILE = (UNBLOCKS, LINKS, CHANGELOG)

RE_MENTION = re.compile(r"@(?=[A-Za-z0-9])")
RE_MARKDOWN = re.compile(r"[\\`*_{}\[\]()<>#+!|~]")
# What starts a block (a list, a rule, a heading underline), and what GitHub links by
# itself (a host with a dot).
RE_BLOCK = re.compile(r"^(?=[-=])|^(\d{1,9})(?=\.(?:\s|$))")
RE_AUTOLINK = re.compile(r"(?<=:)(?=//[^\s/]*\.)|(?<=\bwww)(?=\.)", re.IGNORECASE)
RE_FENCE = re.compile(r"^```sh\n[^\n]*\n```$", re.MULTILINE)  # a command (_shell)
RE_LINK = re.compile(r"\[(`[^`\n]*`|[^\]\n]*)\]\((https://[^)\s]+)\)")
RE_ROUND = re.compile(
    r"^## Round (\d+): (\S+) gate, (\S+) \((\d{4}-\d{2}-\d{2} \d{2}:\d{2})\)", re.MULTILINE
)
RE_REASONS = re.compile(r"^#{2,}\s+(summary|requested changes|findings)\b", re.IGNORECASE)
RE_ENTRY = re.compile(r"^\s*(?:[-*]|\d+\.)\s+(\S.*)$")
RE_SENTENCE = re.compile(r"^(.{15,}?[.!?])(?=\s+[A-Z`*])")
RE_DESCRIPTION = re.compile(r"^##\s+description\s*$", re.IGNORECASE)
RE_SCP = re.compile(r"^(?:[A-Za-z0-9._-]+@)?([A-Za-z0-9.-]+):(?!//)(.+)$")
RE_SLUG = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
RE_PORT = re.compile(r"^[1-9][0-9]{0,4}$")
RE_HOST = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
SSH_HOSTS = {"ssh.github.com": "github.com"}  # GitHub's SSH over the HTTPS port


class Git(Protocol):
    """What the card asks git: a query's output, or None when it fails."""

    @property
    def base(self) -> str | None: ...

    def query(self, *args: str) -> str | None: ...


# ── text ─────────────────────────────────────────────────────────────────────


def one_line(text: str, limit: int = TITLE_MAX) -> str:
    """Untrusted plan text as one line: control and separator characters become
    spaces, @mentions are neutralized (no notification from a mirror), capped."""
    chars = (" " if unicodedata.category(c)[0] in "CZ" else c for c in text)
    flat = " ".join("".join(chars).split())
    return RE_MENTION.sub("@\u2060", flat)[:limit]


def literal(text: str, limit: int = TEXT_MAX) -> str:
    """Untrusted text as the card shows it: never Markdown, HTML nor a marker."""
    flat = one_line(text, limit + 1)
    flat = flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"
    escaped = RE_BLOCK.sub(r"\1\\", RE_MARKDOWN.sub(r"\\\g<0>", flat))
    return RE_AUTOLINK.sub("\u2060", escaped)


def _code(path: str) -> str:
    """A path as a code span (escaped text when it could close the span, or be read as
    one of the mirror's hidden markers)."""
    flat = one_line(path)
    return literal(path) if "`" in flat or "<!--" in flat or not flat else f"`{flat}`"


@dataclass(frozen=True)
class Words:
    """The everyday words of a task or a subtask ("" when the plan has none)."""

    plain: str = ""
    done_when: str = ""
    try_it: str = ""


def words(text: str) -> Words:
    """A spec's words; its description's first paragraph stands in for `- plain:`."""
    sections = sync_plan._sections(text)
    if not sections:
        return Words()
    found = _header_words(sections[0][1])
    if found.plain:
        return found
    described = next((body for head, body in sections if RE_DESCRIPTION.match(head)), [])
    return Words(_paragraph(described), found.done_when, found.try_it)


def task_words(text: str, tid: str) -> Words:
    """The words of task <tid> in its phase file."""
    for head, body in sync_plan._sections(text):
        match = sync_plan.RE_TASK.match(head)
        if match and f"{match[1]}.{match[2]}" == tid:
            return _header_words(body)
    return Words()


def _header_words(body: Iterable[str]) -> Words:
    meta = sync_plan._meta(body)
    return Words(*(str(meta.get(key, "")) for key in ("plain", "done_when", "try_it")))


def _paragraph(lines: Sequence[str]) -> str:
    out: list[str] = []
    for line in lines:
        if line.strip():
            out.append(line.strip())
        elif out:
            break
    return " ".join(out)


# ── the reviews ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Review:
    gate: str
    fid: str
    number: int
    rejected: bool
    stamp: str
    reason: str = ""  # a rejection's first reason, one sentence


def reviews(text: str, fid: str) -> list[Review]:
    """The rounds of one progress/review_history/ file, in its order."""
    heads = list(RE_ROUND.finditer(text))
    out = []
    for k, head in enumerate(heads):
        end = heads[k + 1].start() if k + 1 < len(heads) else len(text)
        rejected = head[3] == "CHANGES_REQUESTED"
        reason = _reason(text[head.end() : end]) if rejected else ""
        out.append(Review(head[2], fid, int(head[1]), rejected, head[4], reason))
    return out


def _reason(verdict: str) -> str:
    """The first entry of the verdict's Summary, else of what it asks for."""
    found: dict[str, str] = {}
    section = ""
    for line in verdict.splitlines():
        if line.startswith("#"):
            head = RE_REASONS.match(line)
            section = head[1].lower() if head else ""
        elif section and section not in found and (entry := RE_ENTRY.match(line)):
            found[section] = entry[1]
    raw = next((found[k] for k in ("summary", "requested changes", "findings") if k in found), "")
    first = RE_SENTENCE.match(raw)
    return re.sub(r"[*`]", "", first[1] if first else raw).strip()


# ── the repository on the web ────────────────────────────────────────────────


def web_url(remote: str) -> str | None:
    """https://<host>/<owner>/<name> of a remote's address, without any credential in
    it; None for a local path, an ssh alias or anything else that is not a web host."""
    remote = remote.strip()
    if "://" in remote:
        host, path = _address(_split(remote))
    elif scp := RE_SCP.match(remote):
        host, path = scp[1], scp[2]
    else:
        return None
    host = SSH_HOSTS.get(host, host)
    slug = path.strip("/").removesuffix(".git")
    name, colon, port = host.partition(":")
    if colon and not (RE_PORT.match(port) and int(port) < 65536):
        return None  # a misplaced secret, never copied
    return f"https://{host}/{slug}" if RE_HOST.match(name) and RE_SLUG.match(slug) else None


def _split(address: str) -> SplitResult | None:
    try:
        return urlsplit(address)
    except ValueError:
        return None


def _address(parts: SplitResult | None) -> tuple[str, str]:
    """(host, path): the port only of a web address (an ssh one says nothing here)."""
    if parts is None or parts.scheme not in ("https", "http", "ssh"):
        return "", ""
    host = parts.netloc.rpartition("@")[2]
    return (host if parts.scheme == "https" else host.partition(":")[0]), parts.path


@dataclass
class Web:
    """Links into origin's repository: only to what origin already has (never another
    remote's: a commit that only a fork has is a 404 there)."""

    git: Git
    url: str | None = field(init=False)
    prefix: str = field(init=False)  # the project's directory inside the repository
    _pushed: set[str] | None = None
    _trees: dict[tuple[str, tuple[str, ...]], set[str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # the configured address, never the one an `insteadOf` rewrites it to
        self.url = web_url(self.git.query("config", "--get", "remote.origin.url") or "")
        prefix = self.git.query("rev-parse", "--show-prefix")
        self.prefix = (prefix or "").strip()
        if prefix is None:  # nobody knows where the project's files are in it
            self.url = None

    def has(self, sha: str) -> bool:
        """origin has the commit, as far as this clone knows (its remote branches)."""
        if self.url is None or not sha:
            return False
        if self._pushed is None:
            self._pushed = set((self.git.query("rev-list", "--remotes=origin") or "").split())
        return sha in self._pushed

    def files(self, paths: Sequence[str], sha: str) -> dict[str, str]:
        """{path: its link} of the paths that exist at the close commit <sha>, or, for
        work not closed yet (no sha), on the base branch (the file it will change)."""
        base = self.git.base or ""
        if sha:
            rev = ref = sha if self.has(sha) else ""
        else:
            rev = base if base.startswith("origin/") else ""
            ref = base.removeprefix("origin/")
        if self.url is None or not rev or not paths:
            return {}
        there = self._tree(rev, tuple(paths))
        root = f"{self.url}/blob/{quote(ref, safe='/')}/"
        return {p: root + quote(self.prefix + p, safe="/") for p in paths if p in there}

    def _tree(self, rev: str, paths: tuple[str, ...]) -> set[str]:
        key = (rev, paths)
        if key not in self._trees:
            args = ("--literal-pathspecs", "ls-tree", "-z", "--name-only", rev, "--", *paths)
            self._trees[key] = set((self.git.query(*args) or "").split("\0")) - {""}
        return self._trees[key]

    def commit(self, sha: str) -> str | None:
        return f"[commit {sha[:7]}]({self.url}/commit/{sha})" if self.has(sha) else None

    def pull(self, number: int | None) -> str | None:
        if number is None:
            return None
        return f"[PR #{number}]({self.url}/pull/{number})" if self.url else f"PR #{number}"


# ── the card ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Work:
    """What git says of the unit's work: its close commit ("" while open), its PR."""

    sha: str = ""
    pr: int | None = None


class Writer:
    """The cards of one plan, read from the project root."""

    def __init__(self, root: Path, data: Item, cfg: _config.Config, web: Web) -> None:
        self.root, self.data, self.cfg, self.web = root, data, cfg, web
        self.tasks = [t for t in data.get("features") or [] if isinstance(t, dict)]
        self.titles: dict[str, str] = {}
        self.needs: dict[str, list[str]] = {}  # a subtask -> what it depends on
        for owner in [*self.tasks, *(data.get("issues") or [])]:
            self.titles[str(owner["id"])] = str(owner.get("title", ""))
            for sub in owner.get("subtasks") or []:
                self.titles[str(sub["id"])] = str(sub.get("title", ""))
        for sub in (s for t in self.tasks for s in t.get("subtasks") or []):
            self.needs[str(sub["id"])] = [str(d) for d in sub.get("depends") or []]
        self.phase_files = {str(p["id"]): str(p.get("file", "")) for p in data.get("phases") or []}
        self.activated = _changelog.activated(root)
        python = (root / "pyproject.toml").is_file()
        self.python = python and _changelog._template_set(root) != "templates-c"

    def subtask(self, sub: Item, work: Work) -> list[str]:
        sid = str(sub["id"])
        text = self._read(str(sub.get("spec") or ""))
        said = words(text)
        criteria = [str(a.get("criterion", "")) for a in sub.get("acceptance") or []]
        unblocks = [s for s, needs in self.needs.items() if sid in needs]
        rounds = self._rounds([sid])
        return [
            *_block(WHAT, literal(said.plain)),
            *_block("**Done when**", literal(said.done_when) or _bullets(map(literal, criteria))),
            *_block("**How to try it**", self._how(said.try_it, [sub])),
            *_block("**Files**", self._files([(sub, work)])),
            f"{DEPENDS}{self._names(self.needs.get(sid, []))}",
            f"{UNBLOCKS}{self._names(unblocks)}",
            "",
            *_went(rounds, sid),
            *self._links(work, str(sub.get("spec") or "")),
            *_line(self._shape(str(sub.get("layer") or ""), [sid])),
            *_line(self._declared(text)),
        ]

    def task(self, task: Item, work: Work, subs: Sequence[tuple[Item, Work]]) -> list[str]:
        tid = str(task["id"])
        said = task_words(self._read(self.phase_files.get(str(task.get("phase")), "")), tid)
        ids = [str(s["id"]) for s, _ in subs]
        needs = _owners(d for s in ids for d in self.needs.get(s, []))
        wanted = _owners(s for s, deps in self.needs.items() if set(deps) & set(ids))
        plain = said.plain or str(task.get("goal") or "")
        return [
            *_block(WHAT, literal(plain)),
            *_block("**Done when**", literal(said.done_when)),
            *_block("**How to try it**", self._how(said.try_it, [s for s, _ in subs])),
            *_block("**Files**", self._files(subs)),
            f"{DEPENDS}{self._names(n for n in needs if n != tid)}",
            f"{UNBLOCKS}{self._names(n for n in wanted if n != tid)}",
            "",
            *_went(self._rounds([tid, *ids]), tid),
            *self._links(work, ""),
            *_line(self._shape(str(task.get("layer") or ""), ids)),
            *_line(self._fragment(tid)),
        ]

    # pieces
    def _how(self, try_it: str, subs: Sequence[Item]) -> str:
        steps, command = literal(try_it), try_command(subs) if self.python else ""
        if not command:
            return steps or _tests(subs)
        return f"{steps}\n\n{command}" if steps else command

    def _read(self, rel: str) -> str:
        if not rel:
            return ""
        try:
            return (self.root / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return ""

    def _names(self, ids: Iterable[str]) -> str:
        shown = [f"{one_line(i, 40)} {literal(self.titles.get(i, ''), 80)}".strip() for i in ids]
        return "; ".join(shown) or "nothing"

    def _rounds(self, ids: Sequence[str]) -> list[Review]:
        """Every round of <ids>, oldest first."""
        found = []
        for fid in ids:
            found += reviews(self._read(f"progress/review_history/{fid}.md"), fid)
        return sorted(found, key=lambda r: r.stamp)

    def _files(self, subs: Sequence[tuple[Item, Work]]) -> str:
        """Every file once, with the link of the last subtask that has one for it."""
        links: dict[str, str | None] = {}
        for sub, work in subs:
            paths = [str(f) for f in sub.get("files") or []]
            found = self.web.files(paths, work.sha)
            links.update({p: found.get(p) or links.get(p) for p in paths})
        return _bullets(f"[{_code(p)}]({url})" if url else _code(p) for p, url in links.items())

    def _links(self, work: Work, spec: str) -> list[str]:
        shown = [self.web.commit(work.sha), self.web.pull(work.pr)]
        if spec and work.sha:
            doc = f"docs/reference/{Path(spec).name}"
            url = self.web.files([doc], work.sha).get(doc)
            shown.append(f"[reference doc]({url})" if url else None)
        found = " · ".join(s for s in shown if s)
        return _line(f"{LINKS}{found}" if found else "")

    def _shape(self, layer: str, ids: Sequence[str]) -> str:
        rating = _review_risk.Rating()
        for sid in ids:
            rating = rating.merge(self._rating(sid))
        parts = [f"**Layer:** {literal(layer, 60)}"] if layer else []
        if ids:
            surfaces = f" ({', '.join(rating.surfaces)})" if rating.surfaces else ""
            parts.append(f"**Risk:** {rating.risk or 'normal'}{surfaces}")
        return " · ".join(parts)

    def _rating(self, sid: str) -> _review_risk.Rating:
        """The one its gates use; a rating they would refuse is not the card's to report."""
        try:
            return _review_risk.resolve(self.root, sid, self.cfg, self.data)[0]
        except (_review_risk.RatingError, OSError, ValueError):
            return _review_risk.Rating()

    def _declared(self, text: str) -> str:
        """A subtask's changelog declaration (one its gate would refuse: nothing)."""
        if not self.activated:
            return ""
        try:
            found = _changelog.parse_declaration(text)
        except ValueError:
            return ""
        if found is None:
            return ""
        said = f"nothing to tell: {found.none}" if found.none else ", ".join(found.kinds)
        return CHANGELOG + literal(said) + _breaks(found.incompatible)

    def _fragment(self, tid: str) -> str:
        """A task's changelog entry: its fragment, or its lines once in CHANGELOG.md."""
        if not self.activated:
            return ""
        text = self._read(f"{_changelog.FRAGMENTS}/{tid}.md")
        if not text:
            told = " / ".join(_released(self._read(str(_changelog.CHANGELOG)), tid))
            return CHANGELOG + literal(told) if told else ""
        try:
            found = _changelog.parse_fragment(text, tid)
        except ValueError:
            return ""
        lines = [f"{name}: {entry}" for name, items in found.entries.items() for entry in items]
        said = f"nothing to tell: {found.none}" if found.none else " / ".join(lines)
        return CHANGELOG + literal(said) + _breaks(found.incompatible)


def _released(changelog: str, tid: str) -> list[str]:
    """A task's entries in CHANGELOG.md, as _changelog.consolidate writes them:
    `- <entry> (<N.M>)` under `### <Section>`."""
    out, section = [], ""
    for line in changelog.splitlines():
        if line.startswith("#"):
            section = line.lstrip("# ").strip()
        elif line.startswith("- ") and line.endswith(f" ({tid})"):
            out.append(f"{section}: {line[2:].removesuffix(f' ({tid})')}")
    return out


def _breaks(what: str) -> str:
    return f" · **Breaks:** {literal(what, 300)}" if what else ""


def _owners(sids: Iterable[str]) -> list[str]:
    """The tasks (or issues) of some subtasks, each once, in their order."""
    return list(dict.fromkeys(sid.rpartition(".")[0] for sid in sids))


def _block(head: str, text: str) -> list[str]:
    return [head, text, ""] if text else []


def _line(text: str) -> list[str]:
    return [text, ""] if text else []


def _bullets(rows: Iterable[str]) -> str:
    found = [row for row in rows if row]
    more = [f"… and {len(found) - LIST_MAX} more"] if len(found) > LIST_MAX else []
    return "\n".join(f"- {row}" for row in [*found[:LIST_MAX], *more])


def _tests(subs: Sequence[Item]) -> str:
    named = (str(a.get("test", "")).split("::")[0] for s in subs for a in s.get("acceptance") or [])
    paths = [p for p in dict.fromkeys(p.strip() for p in named) if p]
    if not paths:
        return ""
    more = f" and {len(paths) - LIST_MAX} more" if len(paths) > LIST_MAX else ""
    return f"Its acceptance tests: {', '.join(map(_code, paths[:LIST_MAX]))}{more}"


def try_command(subs: Sequence[Item]) -> str:
    """The command that runs exactly the acceptance tests of <subs>, as a code block to
    copy; their whole files (and why) when the names do not fit or cannot be written;
    "" when not even those can. Never a shortened command."""
    named = (str(a.get("test", "")).strip() for s in subs for a in s.get("acceptance") or [])
    tests = [t for t in dict.fromkeys(named) if t]
    whole = {t for t in tests if "::" not in t}
    tests = [t for t in tests if t in whole or t.partition("::")[0] not in whole]
    if not tests:
        return ""
    writable = all(map(_writable, tests))
    if writable and len(command := PYTEST + shlex.join(tests)) <= TEXT_MAX:
        return _shell(command)
    files = list(dict.fromkeys(t.partition("::")[0] for t in tests))
    if not all(map(_writable, files)):
        return ""
    command = PYTEST + shlex.join(files)
    if len(command) > FILES_COMMAND_MAX:
        return ""
    return f"{_shell(command)}\n{TOO_LONG if writable else UNWRITABLE}"


def _writable(test: str) -> bool:
    """Can be copied as it is: not an option nor an argument file of pytest, nothing
    invisible or that breaks the line, nothing read as one of the mirror's markers."""
    hidden = any(unicodedata.category(c)[0] == "C" or c in "\u2028\u2029" for c in test)
    return bool(test) and not test.startswith(("-", "@")) and not hidden and "<!--" not in test


def _shell(command: str) -> str:
    """One line that starts with `uv`: nothing in it can close the block."""
    return f"```sh\n{command}\n```"


def _went(rounds: Sequence[Review], own: str) -> list[str]:
    if not rounds:
        return []
    rejected = [r for r in rounds if r.rejected]
    if not rejected:
        return ["**How it went:** Codex asked for no changes", ""]
    times = "1 time" if len(rejected) == 1 else f"{len(rejected)} times"
    rows = []
    for r in rejected[-REJECTIONS_MAX:]:
        where = f"{literal(r.gate, 40)} gate{'' if r.fid == own else f' of {r.fid}'}"
        why = f": {literal(r.reason, REASON_MAX)}" if r.reason else ""
        rows.append(f"- {where}, round {r.number}{why}")
    earlier = len(rejected) - len(rows)
    rows += [f"- … and {earlier} earlier"] if earlier else []
    return [f"**How it went:** Codex asked for changes {times}", *rows, ""]


def same_story(shown: str, new: str) -> bool:
    """Another person's card needs no rewrite: <new> says the same as the card, volatile
    lines and links aside, and has no link to add to it (a clone that knows less never
    takes one away, so two clones never undo each other)."""

    def parts(body: str) -> tuple[list[str], str]:
        """(its commands, to compare as written; the rest, whose links are Markdown)"""
        body = body.replace("\r\n", "\n")
        return RE_FENCE.findall(body), RE_FENCE.sub("", body)

    def lasting(body: str) -> list[str]:
        rows = (row.rstrip() for row in body.split("\n"))
        return [RE_LINK.sub(r"\1", r) for r in rows if r and not r.startswith(VOLATILE)]

    def links(body: str) -> set[str]:
        return {url for _, url in RE_LINK.findall(body)}

    (was, old), (now, rest) = parts(shown), parts(new)
    return was == now and lasting(old) == lasting(rest) and not links(rest) > links(old)
