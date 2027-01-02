"""What a pack may be and what it may cite (Track 2, E2).

A pack is `packs/<name>/`, with two files: `SKILL.md`, which is all that an agent gets, and
`PROVENANCE.toml`, which says where it comes from and that Codex approved that exact text.
Most of it starts as a text of ECC (`catalog/ecc/`), which names ECC's own agents, commands,
hooks and skills: here none of them exists, so none may stay. Nor may it name something of
the harness that the harness does not have. The checks of Codex (`codex/checks/*.md`) follow
the same rule about names.

This is a lint, not a parser: it finds a name in the ways a text cites one (in code marks, as
a /command, in a path, next to "agent" or "skill"…). Codex reads each pack all the same.
"""

from __future__ import annotations

import dataclasses
import datetime
import hashlib
import re
import tomllib
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import _standards
from conftest import TOOLKIT

ECC_REPO = "https://github.com/affaan-m/ECC"
# Its texts that are not under its MIT license (Apache-2.0, CC-BY-SA-4.0) or that are somebody
# else's: PROVENANCE.toml has no way to say it, so no pack can come from them.
NOT_UNDER_MIT_OF_ECC = frozenset(
    {
        "skills/carrier-relationship-management", "skills/context-and-decisions",
        "skills/customs-trade-compliance", "skills/energy-procurement",
        "skills/inventory-demand-planning", "skills/logistics-exception-management",
        "skills/osint-investigation", "skills/production-scheduling",
        "skills/quality-nonconformance", "skills/returns-reverse-logistics",
    }
)  # fmt: skip
SKILL, PROVENANCE, INDEX = "SKILL.md", "PROVENANCE.toml", "index.toml"


@dataclass(frozen=True, slots=True)
class Names:
    """The names of ECC (catalog/ecc/names.toml)."""

    agents: frozenset[str] = frozenset()
    commands: frozenset[str] = frozenset()
    hooks: frozenset[str] = frozenset()
    skills: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Ours:
    """What a pack can name: what this toolkit has."""

    root: Path | None = None
    packs: Path | None = None
    agents: frozenset[str] = frozenset()
    gates: frozenset[str] = frozenset()
    targets: frozenset[str] = frozenset()
    skills: frozenset[str] = frozenset()  # and the packs: an agent loads both the same way


NOTHING = Ours()


def _names() -> Names:
    data = tomllib.loads((TOOLKIT / "catalog/ecc/names.toml").read_text("utf-8"))
    return Names(**{kind: frozenset(listed) for kind, listed in data.items()})


NAMES = _names()


def ours_of(toolkit: Path) -> Ours:
    """Read from the files that define each thing, so that a new one counts by itself."""
    launcher = (toolkit / "lib/review_with_codex.sh").read_text("utf-8")
    # Each gate is a case that sets its ROLE: `  plan|code) ID=…; ROLE="$CODEX_DIR/reviewer.md" ;;`
    cases = re.findall(r'^  ([a-z|-]+)\) .*ROLE="\$CODEX_DIR/([a-z-]+)\.md"', launcher, re.M)
    makefiles = [toolkit / name for name in ("templates/Makefile", "templates-c/Makefile")]
    makefiles.append(toolkit / "lib/harness.mk")
    rules = "\n".join(path.read_text("utf-8") for path in makefiles)
    skills = [page.parent for page in (toolkit / "skills").rglob(SKILL)]
    top = [path for path in (toolkit / "skills").iterdir() if path.is_dir()]
    return Ours(
        root=toolkit,
        packs=toolkit / "packs",
        agents=frozenset(
            {p.stem for p in (toolkit / "agents").glob("*.md")} | {c[1] for c in cases}
        ),
        gates=frozenset(gate for names, _ in cases for gate in names.split("|")) - {"doc"},
        targets=frozenset(re.findall(r"^([a-z][\w-]*):(?!=)", rules, re.M)),
        skills=frozenset(path.name for path in [*skills, *top]) | _pack_names(toolkit / "packs"),
    )


def _pack_names(packs: Path) -> frozenset[str]:
    return frozenset(path.name for path in packs.iterdir() if path.is_dir())


# ── the parts of a text ──────────────────────────────────────────────────────

RE_FENCE = re.compile(r"^[ \t>]*(`{3,}|~{3,}).*?(?:^[ \t>]*\1[`~]*[ \t]*$|\Z)", re.M | re.S)
# Where a sentence ends: a blank line, a list item, a heading, a row of a table or a full stop.
RE_SENTENCE_END = re.compile(r"\n\s*\n|\n(?=\s*(?:[-*+]|\d+[.)]|#+|\|)\s?)|(?<=[.!?])\s+|(?<=\|)\n")


def _parts(text: str) -> Iterator[tuple[str, bool]]:
    """Each sentence of the prose, in one line, and each line of a code block (True)."""
    at = 0
    for block in RE_FENCE.finditer(text):
        yield from _sentences(text[at : block.start()])
        yield from ((line, True) for line in block[0].splitlines())
        at = block.end()
    yield from _sentences(text[at:])


def _sentences(text: str) -> Iterator[tuple[str, bool]]:
    for sentence in RE_SENTENCE_END.split(text):
        if sentence and sentence.strip():
            yield re.sub(r"\s+", " ", sentence).strip(), False


# ── a reference to ECC ───────────────────────────────────────────────────────

# Names of ECC with a hyphen that any text can have for another reason («error-handling
# code»): these need a sign that they are cited. Any other is a reference wherever it is.
ORDINARY = frozenset(
    {
        "api-design", "code-review", "context-budget", "contract-first", "cost-tracking",
        "database-migrations", "design-system", "e2e-testing", "error-handling", "git-workflow",
        "hexagonal-architecture", "pre-compact", "quality-gate", "security-review",
        "security-scan", "session-end", "session-start", "test-coverage",
    }
)  # fmt: skip
# Words that are also code («never use `eval`»): in code marks alone they are no reference.
CODE_WORDS = frozenset(
    {
        "aside", "benchmark", "blueprint", "checkpoint", "docs", "e2e", "eval", "learn",
        "observe", "observer", "plan", "pm2", "pr", "projects", "promote", "prune", "sessions",
        "verify",
    }
)  # fmt: skip
KINDS = {
    "agents": "(?:sub)?agents?",
    "commands": "commands?",
    "hooks": "hooks?",
    "skills": "skills?",
}
OPEN, CLOSE = r"[`*\"'\[(]*", r"[`*\"'\])]*"
RE_METHOD = re.compile(r"\b(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+/$")
RE_FOLDER = re.compile(r"(?:^|[\s/`\"'(])(?:agents|skills|commands|hooks|packs)/$")


@dataclass(frozen=True, slots=True)
class _Mention:
    """A name of ECC in a sentence or a line of code, with what is around it."""

    name: str
    before: str
    after: str
    code: bool

    @property
    def distinctive(self) -> bool:
        """react-testing, not docs: with one word alone, any text has it."""
        return "-" in self.name or ":" in self.name


def ecc_references(text: str, names: Names, ours: Ours) -> list[str]:
    """The names of ECC that `text` cites, sorted. One that the harness has too, as a skill or
    a pack, is a reference to ours, but not with ECC's prefix (`ecc:docs`)."""
    found = {
        mention.name
        for part, code in _parts(text)
        for mention in _mentions(part, code, names)
        if _is_cited(mention, names)
        and (mention.name not in ours.skills or _with_prefix(mention, names))
    }
    return sorted(found)


def _mentions(part: str, code: bool, names: Names) -> Iterator[_Mention]:
    for match in _regex(names).finditer(part):
        before, after = part[: match.start()], part[match.end() :]
        yield _Mention(match[0].lower(), before, after, code)


_REGEXES: dict[Names, re.Pattern[str]] = {}


def _regex(names: Names) -> re.Pattern[str]:
    """Any name as a whole word, the longest first: a hook has others inside (pre:compact)."""
    if names not in _REGEXES:
        every = names.agents | names.commands | names.hooks | names.skills
        listed = "|".join(re.escape(name) for name in sorted(every, key=lambda n: (-len(n), n)))
        _REGEXES[names] = re.compile(rf"(?<![\w-])(?:{listed})(?![\w-])", re.I)
    return _REGEXES[names]


def _is_cited(mention: _Mention, names: Names) -> bool:
    ways: tuple[Callable[[_Mention, Names], bool], ...] = (
        _has_no_other_meaning, _as_command, _in_a_path, _with_prefix, _in_marks, _next_to_its_kind,
    )  # fmt: skip
    if re.search(r"\bmake\s$", mention.before):  # a target: `unknown_references` looks at it
        return False
    return any(way(mention, names) for way in ways)


def _has_no_other_meaning(mention: _Mention, names: Names) -> bool:
    return mention.distinctive and mention.name not in ORDINARY


def _as_command(mention: _Mention, names: Names) -> bool:
    """/react-review, but not the /projects of an API nor a piece of a path."""
    if mention.name not in names.agents | names.commands | names.skills:
        return False
    starts = re.search(r"(?:^|[\s`(*])/$", mention.before)
    return (
        bool(starts)
        and mention.after[:1] not in {"/", "{"}
        and not RE_METHOD.search(mention.before)
    )


def _in_a_path(mention: _Mention, names: Names) -> bool:
    page = re.match(r"(?:/SKILL)?\.md\b", mention.after)
    named = mention.name in names.agents | names.skills or mention.name not in CODE_WORDS
    return bool(RE_FOLDER.search(mention.before) or (page and named))


def _with_prefix(mention: _Mention, names: Names) -> bool:
    prefix = r"(?:\b(?:ecc|everything-claude-code|project):|subagent_type\s*[=:]\s*[\"'])$"
    return bool(re.search(prefix, mention.before, re.I))


def _in_marks(mention: _Mention, names: Names) -> bool:
    """`name`, **name**, [name]."""
    if mention.code or mention.name in CODE_WORDS:
        return False
    marks = ("`", "`"), ("**", "**"), ("[", "]"), ('"', '"')
    return any(mention.before.endswith(a) and mention.after.startswith(b) for a, b in marks)


def _next_to_its_kind(mention: _Mention, names: Names) -> bool:
    """«the planner agent», and a list of them («Skills: a, b»). The word has to be that of its
    own kind («verify that the command…» is not a reference)."""
    kinds = [kind for kind in KINDS if mention.name in getattr(names, kind)]
    return any(_beside(mention, KINDS[kind]) or _listed(mention, KINDS[kind]) for kind in kinds)


def _listed(mention: _Mention, word: str) -> bool:
    return mention.distinctive and bool(
        re.search(rf"(?<![\w/.-]){word}\b[^:]*:\s.*$", mention.before, re.I)
    )


def _beside(mention: _Mention, word: str) -> bool:
    after = re.match(rf"{CLOSE}\s+{word}\b(?!-)", mention.after, re.I)
    before = re.search(rf"(?<![\w-]){word}\s*[:(]?\s*{OPEN}$", mention.before, re.I)
    return bool(after or before)


# ── a reference to something of ours ─────────────────────────────────────────

SPAN = r"\**`/?[\w:.-]+`\**"
SPANS = rf"{SPAN}(?:(?:\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+|\s*/\s*){SPAN})*"
THINGS = {"agent": "(?:sub)?agents?", "gate": "gates?", "skill": "skills?"}
RE_NAMED = {
    thing: re.compile(
        rf"(?P<a>{SPANS})\s+{word}\b(?!-)|(?<![\w-])(?<!user )(?<!User ){word}:?\s+(?P<b>{SPANS})",
        re.I,
    )
    for thing, word in THINGS.items()
}
# Without marks, only what can be nothing else: «the react-expert agent», «Agent: react-expert».
BARE = r"([a-z0-9]+(?:-[a-z0-9]+)+)"
RE_BARE = {
    thing: re.compile(rf"\b[Tt]he\s+{BARE}\s+{word}\b(?!-)|(?<![\w-])(?i:{word}):\s+{BARE}")
    for thing, word in THINGS.items()
}
RE_CODEX_GATE = re.compile(r"\bCodex(?:'s)?\s+([a-z-]+)\s+gate\b")
RE_SUBAGENT = re.compile(r"subagent_type\s*[=:]\s*[\"']([\w:.-]+)[\"']")
RE_MAKE = re.compile(r"(?:^|[;&|]|^\s*\$)\s*(?:\w+=\S*\s+)*make\s+([^;&|#]*)")
RE_NO_TARGET = re.compile(r"-|\d+$|\w+=[^'\"]*$")  # an option, the number of -j, a variable
MAKE_OPTIONS_WITH_VALUE = frozenset(
    {"-C", "--directory", "-f", "--file", "--makefile", "-I", "--include-dir", "-o", "-W"}
)
RE_BESIDE = re.compile(r"\.\./[\w-]+/SKILL\.md")  # the next folder: another skill or pack
RE_PATH = re.compile(
    r"(?<![\w./-])(?:\.{1,2}/)*"
    r"((?:\.claude/(?:agents|codex|commands|hooks|skills)|agents|codex/checks|packs|skills)"
    r"/[\w.-]*\w(?:/[\w.-]*\w)*)"
)


def unknown_references(text: str, ours: Ours) -> list[str]:
    """What `text` names as an agent, gate, make target, skill or path of the harness that the
    harness does not have, as «kind name», sorted."""
    found: set[str] = set()
    for part, code in _parts(text):
        found |= {
            f"{thing} {name}" for thing, name in _named(part) if name not in _all(ours, thing)
        }
        found |= {f"target {name}" for name in _targets(part, code) if name not in ours.targets}
        found |= {f"path {path}" for path in RE_PATH.findall(part) if not _exists(path, ours)}
        found |= {
            f"path {path}"
            for path in RE_BESIDE.findall(part)
            if not _exists(path.replace("..", ".claude/skills", 1), ours)
        }
    return sorted(found)


def _all(ours: Ours, thing: str) -> frozenset[str]:
    return {"agent": ours.agents, "gate": ours.gates, "skill": ours.skills}[thing]


def _named(part: str) -> Iterator[tuple[str, str]]:
    for thing, regex in RE_NAMED.items():
        for match in regex.finditer(part):
            spans = match["a"] or match["b"]
            yield from ((thing, name) for name in re.findall(r"`/?([\w:.-]+)`", spans))
    for thing, regex in RE_BARE.items():
        yield from ((thing, before or after) for before, after in regex.findall(part))
    yield from (("gate", name) for name in RE_CODEX_GATE.findall(part))
    yield from (("agent", name) for name in RE_SUBAGENT.findall(part))


def _targets(part: str, code: bool) -> Iterator[str]:
    """`make lint test`, in code marks or as a line of a block, also after other commands."""
    for command in [part] if code else re.findall(r"`([^`]+)`", part):
        for arguments in RE_MAKE.findall(command):
            yield from _targets_of(arguments.split())


def _targets_of(words: list[str]) -> Iterator[str]:
    """Without the options, their values nor the variables. Up to a word that is no target: a
    quoted value with spaces, a `<target>`."""
    for before, word in zip(["", *words], words, strict=False):
        if before in MAKE_OPTIONS_WITH_VALUE or RE_NO_TARGET.match(word):
            continue
        if not re.fullmatch(r"[A-Za-z][\w.-]*", word):
            return
        yield word


def _exists(path: str, ours: Ours) -> bool:
    """`.claude/skills/` has the links to skills/ and to the packs; the other folders of
    .claude/ are the toolkit's."""
    inside = path.removeprefix(".claude/")
    places = [ours.root / inside] if ours.root and not path.startswith("packs/") else []
    if ours.packs and path.startswith((".claude/skills/", "packs/")):
        places.append(ours.packs / inside.partition("/")[2])
    return any(place.exists() for place in places)


# ── the format ───────────────────────────────────────────────────────────────

RE_HIDDEN = re.compile("[\u00ad\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff\U000e0000-\U000e007f]")
# Claude Code runs these as it loads a skill, before anybody reads them.
RE_RUNS = re.compile(r"(?:^|\s)!`|^[ \t]*(?:`{3,}|~{3,})!", re.M)
RE_FRONT = re.compile(r"---\n(.*?)\n---\n", re.S)
# In YAML, text without quotes: more than a word (null is no text), no mark of another type at
# its start, no ": " nor " #" inside.
RE_ONE_LINE = re.compile(r"(?=.* )[A-Za-z0-9](?:(?!: | #|:$).)*")
FRONT_KEYS = ("name", "description")  # nothing else: no tools, model or hooks of its own
PROVENANCE_KEYS = {"repo", "commit", "license", "sources", "review", "changes"}


def _read(path: Path) -> str | None:
    """A file that is one, without execution permission, in UTF-8."""
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o111:
        return None
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return None


def _text_faults(text: str, ours: Ours) -> list[str]:
    out = [f"it still names {name!r}, of ECC" for name in ecc_references(text, NAMES, ours)]
    out += [f"the harness has no {thing}" for thing in unknown_references(text, ours)]
    if RE_HIDDEN.search(text):
        out.append("it has hidden characters")
    if RE_RUNS.search(text):
        out.append("it runs a command when it is loaded (!`…`)")
    return out


def pack_faults(folder: Path, ours: Ours) -> list[str]:
    """What is wrong with a pack, one line each."""
    if folder.is_symlink() or not folder.is_dir():
        return [f"{folder.name}: it is a link or not a folder"]
    entries = {path.name for path in folder.iterdir()}
    out = [
        f"{name}: a pack only has {SKILL} and {PROVENANCE}"
        for name in entries - {SKILL, PROVENANCE}
    ]
    texts = {name: _read(folder / name) for name in (SKILL, PROVENANCE)}
    out += [f"{name}: missing, or not a plain text file" for name, t in texts.items() if t is None]
    skill, provenance = texts[SKILL], texts[PROVENANCE]
    if skill is not None:
        out += _skill_faults(folder.name, skill, ours)
    if skill is not None and provenance is not None:
        out += _provenance_faults(provenance, skill)
    return [f"{folder.name}: {fault}" for fault in sorted(out)]


def _skill_faults(name: str, text: str, ours: Ours) -> list[str]:
    out = _text_faults(text, ours)
    size = len(text.encode())
    if size > _standards.MAX_PACK_BYTES:
        out.append(f"{size:,} bytes, over the limit of {_standards.MAX_PACK_BYTES:,}")
    front = RE_FRONT.match(text)
    if front is None:
        return [*out, "no front matter"]
    if not text[front.end() :].strip():
        out.append("no text after the front matter")
    lines = [line.partition(": ") for line in front[1].splitlines()]
    keys = {key: value.strip() for key, _, value in lines}
    if sorted(key for key, _, _ in lines) != sorted(FRONT_KEYS):
        out.append(f"front matter: only name and description, once each: not {', '.join(keys)}")
    if keys.get("name") != name:
        out.append("front matter: name must be that of its folder")
    if not RE_ONE_LINE.fullmatch(keys.get("description", "")):
        out.append("front matter: description must be one line of text")
    return out


def _provenance_faults(text: str, skill: str) -> list[str]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return [f"{PROVENANCE}: {exc}"]
    rules: dict[str, bool] = {
        "repo": data.get("repo") == ECC_REPO,
        "commit": bool(re.fullmatch(r"[0-9a-f]{40}", str(data.get("commit")))),
        "license": data.get("license") == "MIT",  # its text: catalog/ecc/LICENSE
        "sources": _right_sources(data.get("sources")),
        "changes": _right_changes(data.get("changes", [])),
        **_review_rules(data.get("review"), skill),
    }
    wrong = [*(key for key, right in rules.items() if not right), *(set(data) - PROVENANCE_KEYS)]
    return [f"{PROVENANCE}: wrong {key}" for key in wrong]


def _review_rules(review: object, skill: str) -> dict[str, bool]:
    if not isinstance(review, Mapping) or set(review) != {"verdict", "date", "sha256"}:
        return {"review": False}
    return {
        "review verdict": review["verdict"] == "APPROVED",
        "review date": isinstance(review["date"], datetime.date),
        "review sha256 (not the text Codex approved)": review["sha256"]
        == hashlib.sha256(skill.encode()).hexdigest(),
    }


def _right_sources(sources: object) -> bool:
    """skills/<name> or agents/<name>, of any version of ECC: names.toml never forgets one."""
    known = {f"skills/{name}" for name in NAMES.skills} | {
        f"agents/{name}" for name in NAMES.agents
    }
    known -= NOT_UNDER_MIT_OF_ECC
    return (
        isinstance(sources, list)
        and bool(sources)
        and all(isinstance(source, str) and source in known for source in sources)
    )


def _right_changes(changes: object) -> bool:
    """Before and after of each replaced name; after is "" if the sentence went away."""
    return isinstance(changes, list) and all(_right_change(change) for change in changes)


def _right_change(change: Any) -> bool:
    if not isinstance(change, Mapping) or set(change) != {"before", "after"}:
        return False
    return all(isinstance(value, str) for value in change.values()) and bool(
        change["before"].strip()
    )


def packs_faults(packs: Path, ours: Ours) -> list[str]:
    """What is wrong with packs/: each pack, and that the index says the same as the folders."""
    ours = dataclasses.replace(ours, packs=packs, skills=ours.skills | _pack_names(packs))
    index = _standards.load_index(packs / INDEX)
    entries = {path.name: path for path in packs.iterdir() if path.name != INDEX}
    out = [f"{name}: {INDEX} has it, packs/ does not" for name in index if name not in entries]
    for name, path in sorted(entries.items()):
        out += pack_faults(path, ours)
        if name not in index:
            out.append(f"{name}: {INDEX} does not have it")
        elif (page := path / SKILL).is_file() and page.stat().st_size != index[name].size:
            out.append(f"{name}: size in {INDEX} is not that of its {SKILL}")
    return out


def check_faults(checks: Path, ours: Ours) -> list[str]:
    """What is wrong with the texts of codex/checks/: names, hidden text and commands."""
    out = []
    for path in sorted(checks.iterdir()):
        text = None if path.name == INDEX or path.suffix != ".md" else _read(path)
        if path.name == INDEX:
            continue
        faults = ["not a plain .md"] if text is None else _text_faults(text, ours)
        out += [f"{path.name}: {fault}" for fault in faults]
    return out
