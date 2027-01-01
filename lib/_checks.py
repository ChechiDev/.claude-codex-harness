#!/usr/bin/env python3
"""Checks of a project: `[checks]` of harness.toml (Track 2).

The toolkit's codex/checks/index.toml describes each check (format in its header). The
selection is read by `_config.load_checks` alone; this module compares it with the index
and is the only one that says which checks a subtask gets (`resolve`).

The base checks apply in every project, with or without the section. Only harness.toml,
which Claude cannot write, takes one away (`off`) or says that a point does not apply
(`[checks.not_applicable]`, with the reason); a point nobody decided on applies.

Codex is the only one that reads the text of a check. In the plan gate it gets those of the
subtask and writes in its approval what the implementer will know of them, `## Will be
checked`: `short_list_problem` says what is wrong with that section, and the approval is not
valid while it says something (_verdict.py and the seal of _guard.py, so in manual mode too).
In the code gate it gets those for code review, and that list to judge the code and the report
of the implementer with; `approval_entries` binds the approval to both.

Usage: python3 _checks.py check
         the `make check` rules. Without [checks] it prints nothing and the index is not
         read. A name or a point the index does not have is a WARN with its fix, and so is
         an index that cannot be read (a fault of the toolkit, not of the project). Exit 1
         only for a malformed [checks]. A harness.toml that cannot be read at all is left
         to the checks that already report it.
       python3 _checks.py for <N.M.K|ISS-n.k>
         the checks of the subtask, one per line: the base ones in the order of the index,
         then the chosen ones in theirs, each followed by its points that apply, as
         <check>.<point>. It never prints a partial list: an unknown subtask, an unknown
         name or a file it cannot read is a [FAIL] on stderr and exit 1.
       python3 _checks.py gate <plan|code|task|issue> <N.M.K|ISS-n.k|N.M|ISS-n>
         for review_with_codex.sh: what the prompt of that gate says of the checks. plan: the
         path of each one, whatever its `gates` in the index, its names and the request of the
         section. code: the path of those whose `gates` have code, and the approved section;
         without it the gate cannot run, except for a finished subtask, whose plan gate never
         runs again. task, issue: only the names and summaries of those of its subtasks.
         Nothing when none applies. Same errors as `for`, and a text that cannot be read is
         one. A text over MAX_TEXT_BYTES, or texts that with the packs of the gate add up to
         more than _standards.MAX_GATE_BYTES, are a [WARN] on stderr: never cut.
"""

from __future__ import annotations

import difflib
import re
import sys
import tomllib
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _config
import _harness
import _review_risk
import _standards
from _standards import IndexFormatError, ResolveError
from _status import say
from _verdict_read import has_two_verdicts, read_regular, verdict_token

INDEX = Path(__file__).resolve().parent.parent / "codex" / "checks" / "index.toml"
RELEASES = "releases"
GATES = ("task", "plan", "code", "security", "task-close", "phase-close", RELEASES)
CHECK_KEYS = _standards.PACK_KEYS | {"file", "base", "points"}
EVERY_SUBTASK = "**"  # this glob also takes a subtask without files: (only tests)
WHERE = f"{_config.CONFIG_FILE} [checks]"
PLAN_GATE, CODE_GATE = "plan", "code"
OWNER_GATES = ("task", "issue")  # they approve the specs of their subtasks
MAX_TEXT_BYTES = 6_000  # what a reviewer should read at most of each text
LIST_TITLE = "## Will be checked"
MIN_LINES, MAX_LINES = 3, 6
LINE_FORMAT = "- <name>: <what will be checked, in this subtask>"
NOT_ANNOUNCED = "[not announced]"  # in a code review: a failure that the list did not say
# What reading docs/plan/ (or feature_list.json without it) raises: the last three, for valid
# JSON that is not a plan.
_PLAN_ERRORS = (_review_risk.RatingError, OSError, ValueError, KeyError, TypeError, AttributeError)
CANNOT_KNOW = (ResolveError, IndexFormatError, _config.ConfigError)
FINISHED = frozenset({"done", "baseline"})  # their plan gate never runs (again)
RE_HEADING = re.compile(r" {0,3}##?\s")
RE_TITLE = re.compile(rf" {{0,3}}##[ \t]+{LIST_TITLE[3:]}[ \t]*#*[ \t]*")
RE_FENCE = re.compile(r" {0,3}(`{3,}(?=[^`]*$)|~{3,})")
RE_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
RE_BULLET = re.compile(r" {0,3}[-*+][ \t]+(.*)")  # with more indent it is a code block
RE_NOT_MORE_TEXT = re.compile(r"[ \t]*(?:(?:\d+[.)]|[-*+])[ \t]|```|~~~)")  # a list, a code block
# A name as it is, in code, in bold or in both; any other mark is part of the name.
RE_MARKED_NAME = re.compile(r"(?P<b>\*\*)?(?P<c>`)?(?P<name>[a-z0-9.-]+)(?(c)`)(?(b)\*\*)")


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    summary: str
    file: str  # codex/checks/<file>.md
    base: bool
    globs: tuple[str, ...]
    gates: tuple[str, ...]
    size: int  # bytes of its file
    points: dict[str, str] = field(default_factory=dict)  # name: kind of project it is for
    formerly: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Applied:
    """A check that a subtask gets, with the decisions of the human about its points."""

    check: Check
    points: tuple[str, ...]  # the ones that apply
    not_applicable: dict[str, str]  # point: reason

    @property
    def names(self) -> tuple[str, ...]:
        """What the short list can name: its points, or the check itself if it has none."""
        if not self.check.points:
            return (self.check.name,)
        return tuple(f"{self.check.name}.{point}" for point in self.points)


# ── codex/checks/index.toml ──────────────────────────────────────────────────


def load_index(path: Path = INDEX) -> dict[str, Check]:
    """The checks of the toolkit by name. Raises IndexFormatError."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise IndexFormatError(f"{path} is unreadable: {exc}") from exc
    index = {name: _check(name, entry) for name, entry in data.items()}
    _standards._unique_names("check", {name: check.formerly for name, check in index.items()})
    _same_sizes(index.values())
    return index


def _check(name: str, entry: object) -> Check:
    what = f"check {name!r}"
    table = _standards._table(what, name, entry, CHECK_KEYS)
    return Check(
        name=name,
        summary=_standards._summary(what, table["summary"]),
        file=_file(what, table.get("file", name)),
        base=_base(what, table.get("base", False)),
        globs=_standards._globs(what, table["globs"]),
        gates=_standards._gates(what, table["gates"], GATES),
        size=_standards._size(what, table["size"]),
        points=_points(what, table.get("points", {})),
        formerly=_standards._formerly(what, table),
    )


def _file(what: str, value: object) -> str:
    if not isinstance(value, str) or not _standards._is_name(value):
        raise IndexFormatError(f"{what}: file must be the name of its .md, without the suffix")
    return value


def _base(what: str, value: object) -> bool:
    if not isinstance(value, bool):
        raise IndexFormatError(f"{what}: base must be true or false")
    return value


def _points(what: str, value: object) -> dict[str, str]:
    if not isinstance(value, dict) or not all(_standards._is_name(point) for point in value):
        raise IndexFormatError(f"{what}: points must be a table of names (a-z, 0-9, -)")
    return {point: _standards._summary(f"{what}, {point}", kind) for point, kind in value.items()}


def _same_sizes(checks: Iterable[Check]) -> None:
    first: dict[str, Check] = {}
    for check in checks:
        other = first.setdefault(check.file, check)
        if other.size != check.size:
            raise IndexFormatError(
                f"check {check.name!r}: not the size of {other.name!r}, with the same file"
            )


# ── the checks of a subtask ──────────────────────────────────────────────────


def resolve(root: Path, files: Iterable[str], index_path: Path = INDEX) -> tuple[Applied, ...]:
    """The checks that apply to a subtask with these `files`, whatever their gate: the base
    ones in the order of the index, then the chosen ones in theirs. Raises ResolveError,
    IndexFormatError or ConfigError: never a partial list."""
    choice, in_use = _selected(root, index_path)
    paths = [_standards._project_path(rel) for rel in files]
    return tuple(_applied(check, choice.not_applicable) for check in in_use if _takes(check, paths))


def _selected(root: Path, index_path: Path) -> tuple[_config.ChecksChoice, list[Check]]:
    """The choice of the project and the checks that some subtask of it can get."""
    choice = _config.load_checks(root) or _config.ChecksChoice()
    index = load_index(index_path)
    if unknown := list(_unknown(choice, index)):
        raise ResolveError("; ".join(unknown))
    return choice, [c for c in _in_use(choice, index) if set(c.gates) != {RELEASES}]


def _in_use(choice: _config.ChecksChoice, index: Mapping[str, Check]) -> list[Check]:
    """The checks of the project: the base without `off`, and `use`."""
    base = [name for name, check in index.items() if check.base and name not in choice.off]
    return [index[name] for name in dict.fromkeys((*base, *choice.use)) if name in index]


def _takes(check: Check, paths: Sequence[str]) -> bool:
    return EVERY_SUBTASK in check.globs or _standards._applies(check.globs, paths)


def _applied(check: Check, not_applicable: Mapping[str, str]) -> Applied:
    reasons = {
        point: not_applicable[key]
        for point in check.points
        if (key := f"{check.name}.{point}") in not_applicable
    }
    return Applied(check, tuple(p for p in check.points if p not in reasons), reasons)


def print_for(root: Path, item_id: str) -> int:
    try:
        found = resolve(root, _standards.subtask_files(item_id))
    except (ResolveError, IndexFormatError, _config.ConfigError) as exc:
        say("FAIL", f"checks of {item_id}: {exc}", sys.stderr)
        return 1
    for applied in found:
        print(applied.check.name)
        for point in applied.points:
            print(f"{applied.check.name}.{point}")
    return 0


# ── what a Codex gate gets ───────────────────────────────────────────────────


def _of_gate(root: Path, gate: str, item_id: str, index_path: Path = INDEX) -> tuple[Applied, ...]:
    """The checks of a subtask (plan), or of any open one of a task or an issue, without those
    that the human left with no point. The plan is read only if the project has checks."""
    if not _selected(root, index_path)[1]:
        return ()
    files = _files(root, gate, item_id)
    return _with_points(resolve(root, files, index_path)) if files is not None else ()


def _with_points(found: Iterable[Applied]) -> tuple[Applied, ...]:
    return tuple(applied for applied in found if applied.names)


def _given(gate: str, found: Iterable[Applied]) -> list[Applied]:
    """Those whose text that gate gives to Codex."""
    if gate in OWNER_GATES:
        return []
    return [applied for applied in found if gate == PLAN_GATE or gate in applied.check.gates]


def _files(root: Path, gate: str, item_id: str) -> list[str] | None:
    """The `files:` under review; None when no subtask is."""
    if gate not in OWNER_GATES:
        return _standards.files_of(item_id, [_leaf(root, item_id)])
    leaves = [leaf for leaf in _leaves(root) if leaf["status"] not in FINISHED]
    mine = [str(x["id"]) for x in leaves if str(x["id"]).rpartition(".")[0] == item_id]
    if not mine:
        return None
    return [rel for leaf_id in mine for rel in _standards.files_of(leaf_id, leaves)]


def _leaf(root: Path, item_id: str) -> _harness.Item:
    """A subtask as docs/plan/ says, if feature_list.json says the same of it: its gate reviews
    the first and the guards read the second."""
    both = [
        next((leaf for leaf in leaves if leaf["id"] == item_id), None)
        for leaves in (_leaves(root), _standards._leaves())
    ]
    source, listed = both
    if source is None and listed is None:
        raise ResolveError(f"unknown subtask {item_id!r} (N.M.K or ISS-n.k of docs/plan/)")
    if source is None or listed is None or _scope(source) != _scope(listed):
        raise ResolveError(
            f"docs/plan/ and {_harness.FEATURES_FILE} do not say the same of {item_id}: "
            "run make plan"
        )
    return source


def _scope(leaf: _harness.Item) -> tuple[object, bool]:
    return leaf["files"], leaf["status"] in FINISHED


def _leaves(root: Path) -> list[_harness.Item]:
    """The subtasks as docs/plan/ says now, which is what these gates review and seal."""
    try:
        return _harness.leaves(_review_risk.source_plan(root))
    except _PLAN_ERRORS as exc:
        raise ResolveError(f"the plan cannot be read: {exc}") from exc


def _text_of(check: Check) -> Path:
    path = INDEX.parent / f"{check.file}.md"
    if not _standards._readable_inside(path, INDEX.parent):
        raise ResolveError(
            f"the check {check.name!r} has no readable text inside the toolkit, a fault of the "
            "toolkit: update it"
        )
    return path


def _plan_step(found: Sequence[Applied]) -> str:
    lines = [
        "Checks of this subtask: what Codex will look at once its code is written. Read each file",
        "once, at this exact path, and in it only the sections of the checks named here. They are",
        "for the list below; your role still says when a plan is right.",
    ]
    for applied in found:
        lines.append(f"  - {applied.check.name}: {_text_of(applied.check)}")
        lines.append(f"    to name: {', '.join(applied.names)}")
    if left_out := _left_out(found):
        lines += ["Left out by the human, with the reason; do not list them:", *left_out]
    return "\n".join([*lines, *_request()])


def _left_out(found: Iterable[Applied]) -> list[str]:
    return [
        f"  - {applied.check.name}.{point}: {reason}"
        for applied in found
        for point, reason in applied.not_applicable.items()
    ]


def _request() -> list[str]:
    return [
        "If you approve, add this section to your verdict. It is all that the implementer will",
        "know of these checks, because those files are only for you:",
        "",
        LIST_TITLE,
        LINE_FORMAT,
        "",
        f"From {MIN_LINES} to {MAX_LINES} lines, what matters most here, and nothing else in the "
        "section. A name can be repeated.",
        "Each starts with one of the names above, exactly as written, and a colon; then say what",
        "you will look at in this subtask (which function, input or failure), in your own words:",
        "never copy a file nor give its path. The harness refuses an approval without this",
        "section, or with a name that is not above.",
    ]


def _code_step(root: Path, item_id: str, found: Sequence[Applied]) -> str:
    lines = ["Checks of this subtask, on top of your role: nothing here lowers what it asks for."]
    if given := _given(CODE_GATE, found):
        lines += [
            "Read each file once, at this exact path, and in it only the sections of the checks",
            "named here, and apply them to the code under review:",
        ]
        for applied in given:
            lines.append(f"  - {applied.check.name}: {_text_of(applied.check)}")
            lines.append(f"    what applies: {', '.join(applied.names)}")
    if left_out := _left_out(given):
        lines += [
            "Left out by the human, with the reason: do not ask for them, but say so in your",
            "verdict if the code contradicts a reason:",
            *left_out,
        ]
    return "\n".join([*lines, *_judge_list(item_id, _approved_list(root, item_id, found))])


def _judge_list(item_id: str, announced: Sequence[str]) -> list[str]:
    if announced:
        lines = [
            "The implementer cannot read those files. All they were told is this list, approved",
            "with the plan:",
            *(f"  - {line}" for line in announced),
            f"progress/impl_{item_id}.md answers it line by line under `{LIST_TITLE}`. Check each",
            "line in the code, not in the answer. One that the code does not meet, that has no",
            "answer, or whose answer is not true, is a finding: CHANGES_REQUESTED.",
            "A serious failure of these checks that no line of the list says is CHANGES_REQUESTED",
        ]
    else:
        lines = [
            "The plan of this finished subtask has no short list: the implementer was told nothing",
            "of these checks. A serious failure of one of them is CHANGES_REQUESTED",
        ]
    return [
        *lines,
        f"too: start that finding with `{NOT_ANNOUNCED}` and the name of its point. In every",
        "finding say what fails and what would be right, in your own words: never copy those files",
        "nor give their path.",
    ]


def _approved_list(root: Path, item_id: str, found: Sequence[Applied]) -> list[str]:
    """The lines of the short list that the implementer worked with. Raises ResolveError without
    one that is right, except in a finished subtask: its plan gate never runs again."""
    announced, problem = _list_of(root, item_id, found)
    if problem and _leaf(root, item_id)["status"] not in FINISHED:
        raise ResolveError(
            "its code cannot be reviewed without the short list of its plan, and in "
            f"progress/plan_review_{item_id}.md {problem}. Run its plan gate again: "
            f"./harness/review_with_codex.sh plan {item_id}"
        )
    return announced


def _list_of(root: Path, item_id: str, found: Sequence[Applied]) -> tuple[list[str], str]:
    """The lines of the approved short list; without one that is right, none and why."""
    path = root / "progress" / f"plan_review_{item_id}.md"
    data = read_regular(path) or b""
    if has_two_verdicts(data):  # the plan gate refuses it too (_verdict.py)
        return [], "there are two verdicts, by its mixed line endings"
    if verdict_token(b"\n".join(data.splitlines())) != "PLAN_APPROVED":
        return [], "there is no PLAN_APPROVED"
    verdict = data.decode("utf-8", errors="replace")
    if problem := _list_problem(verdict, found):
        return [], problem
    return _list_lines(_sections_of(verdict)[0])[0], ""


def _owner_step(found: Sequence[Applied]) -> str:
    return "\n".join(
        [
            "Checks that Codex will apply later to the code of these subtasks, only by name and",
            "summary (do not look for their files). Confirm that the specs bring the acceptance",
            "criteria that they will need:",
            *(f"  - {applied.check.name}: {applied.check.summary}" for applied in found),
        ]
    )


def _over_limits(root: Path, gate: str, item_id: str, given: Sequence[Applied]) -> Iterator[str]:
    """A warning for each text over its limit, and one for those past the limit of the gate. By
    the names of their checks: Claude runs the gate, and gets no path."""
    sharing: dict[Path, list[str]] = {}
    for applied in given:
        sharing.setdefault(_text_of(applied.check), []).append(applied.check.name)
    sizes = {", ".join(names): path.stat().st_size for path, names in sharing.items()}
    for names, size in sizes.items():
        if size > MAX_TEXT_BYTES:
            yield (
                f"the text of {names} has {size:,} bytes, over the limit of "
                f"{MAX_TEXT_BYTES:,} per text; Codex gets it whole"
            )
    total, past = _pack_bytes(root, gate, _files(root, gate, item_id) or []), []
    for names, size in sizes.items():
        total += size
        if total > _standards.MAX_GATE_BYTES:
            past.append(names)
    if past:
        yield (
            f"with the packs they add up to {total:,} bytes, over the limit of "
            f"{_standards.MAX_GATE_BYTES:,} per gate; past it: {', '.join(past)}. Codex gets "
            "them all"
        )


def _pack_bytes(root: Path, gate: str, files: Iterable[str]) -> int:
    names = _standards.resolve(root, files, gate=gate)
    packs, _ = _standards.skill_files(n for n in names if n not in _standards.PY_SKILLS)
    return sum(path.stat().st_size for path in packs.values())


def print_gate(root: Path, gate: str, item_id: str) -> int:
    try:
        found = _of_gate(root, gate, item_id)
        step = _step(root, gate, item_id, found) if found else ""
        given = _given(gate, found)
        warnings = list(_over_limits(root, gate, item_id, given)) if given else []
    except (ResolveError, IndexFormatError, _config.ConfigError, OSError) as exc:
        say("FAIL", f"checks of {item_id}: {exc}", sys.stderr)
        return 1
    for warning in warnings:
        say("WARN", f"checks of {item_id} ({gate} gate): {warning}", sys.stderr)
    if step:
        print(step)
    return 0


def _step(root: Path, gate: str, item_id: str, found: Sequence[Applied]) -> str:
    if gate == PLAN_GATE:
        return _plan_step(found)
    return _code_step(root, item_id, found) if gate == CODE_GATE else _owner_step(found)


# ── what a code approval was given with ──────────────────────────────────────


def approval_entries(
    root: Path, item_id: str, files: Iterable[str], index_path: Path = INDEX
) -> list[tuple[object, ...]]:
    """What the code gate of a subtask hands over of the checks, for _standards.fingerprint:
    each check for code review with the decisions of the human about its points, and the short
    list, none if it is not right. Nothing when no check applies. The status of the subtask does
    not count: its close changes it. Their texts are not here: they are in codex/, which
    the record covers whole (_gate_run.toolkit_fingerprint). Same errors as `resolve`."""
    found = _with_points(resolve(root, files, index_path))
    if not found:
        return []
    checks = [
        ("check", a.check.name, sorted(a.points), sorted(a.not_applicable.items()))
        for a in _given(CODE_GATE, found)
    ]
    announced, _ = _list_of(root, item_id, found)
    return [*sorted(checks), ("short list", announced)]


# ── the short list of an approved plan ───────────────────────────────────────


def _names(found: Iterable[Applied]) -> list[str]:
    return [name for applied in found for name in applied.names]


def short_list_problem(root: Path, item_id: str, verdict: str, index_path: Path = INDEX) -> str:
    """What is wrong with the `## Will be checked` of the approval of a subtask's plan, or "".
    What cannot be known is a problem too."""
    try:
        return list_problem(root, item_id, verdict, index_path)
    except CANNOT_KNOW as exc:
        return f"its checks cannot be known: {exc}"


def list_problem(root: Path, item_id: str, verdict: str, index_path: Path = INDEX) -> str:
    """The same, only for the list itself: raises CANNOT_KNOW. It is only asked for when some
    check applies, and never of a finished subtask, whatever its checks say now: its approval
    may be older than them, and its plan gate never runs again."""
    if _has_no_checks(root, index_path) or _leaf(root, item_id)["status"] in FINISHED:
        return ""
    found = _of_gate(root, PLAN_GATE, item_id, index_path)
    return _list_problem(verdict, found) if found else ""


def _has_no_checks(root: Path, index_path: Path) -> bool:
    """For sure: the plan does not have to be read."""
    try:
        return not _selected(root, index_path)[1]
    except CANNOT_KNOW:
        return False


def _list_problem(verdict: str, found: Sequence[Applied]) -> str:
    sections = _sections_of(verdict)
    if len(sections) != 1:
        return f"{'more than one' if sections else 'no'} `{LIST_TITLE}` section"
    lines, stray = _list_lines(sections[0])
    if stray:
        return f"`{LIST_TITLE}` only takes lines `{LINE_FORMAT}`, not {stray!r}"
    for line in lines:
        if problem := _line_problem(line, found):
            return f"`{LIST_TITLE}`: {problem}"
    if not MIN_LINES <= len(lines) <= MAX_LINES:
        count = f"{len(lines)} line{'' if len(lines) == 1 else 's'}"
        return f"`{LIST_TITLE}` has {count}, not {MIN_LINES} to {MAX_LINES}"
    return ""


def _sections_of(verdict: str) -> list[list[str]]:
    text = RE_COMMENT.sub("", verdict.replace("\r\n", "\n").replace("\r", "\n"))
    return _sections(text.split("\n"))


def _sections(lines: Iterable[str]) -> list[list[str]]:
    """What is below each title, up to the next heading. A title in a code block is only an
    example; a code block inside the section is part of it, and so a stray line."""
    sections: list[list[str]] = []
    inside, fence = False, ""
    for line in lines:
        mark = RE_FENCE.match(line)
        if fence:
            if mark and mark[1].startswith(fence) and not line.strip(" \t" + fence[0]):
                fence = ""
        elif mark:
            fence = mark[1]
        elif RE_HEADING.match(line):
            inside = RE_TITLE.fullmatch(line) is not None
            if inside:
                sections.append([])
            continue
        if inside:
            sections[-1].append(line)
    return sections


def _list_lines(section: Iterable[str]) -> tuple[list[str], str]:
    """Its bullets, each with the indented text that goes on below it; and the first line that
    is neither, if any."""
    lines: list[str] = []
    for raw in filter(str.strip, section):
        if bullet := RE_BULLET.fullmatch(raw):
            lines.append(bullet.group(1))
        elif lines and raw[0] in " \t" and not RE_NOT_MORE_TEXT.match(raw):
            lines[-1] += f" {raw.strip()}"
        else:
            return lines, raw.strip()
    return lines, ""


def _line_problem(line: str, found: Sequence[Applied]) -> str:
    head, _, text = (part.strip() for part in line.partition(":"))
    if not head or not text:
        return f"each line is `{LINE_FORMAT}`, not {line!r}"
    marked = RE_MARKED_NAME.fullmatch(head)
    name, names = marked["name"] if marked else head, _names(found)
    if name in names:
        return ""
    for applied in found:
        for point, reason in applied.not_applicable.items():
            if name == f"{applied.check.name}.{point}":
                return f"{name!r} does not apply in this project ({reason})"
    close = difflib.get_close_matches(name, names, n=1)
    hint = f"did you mean {close[0]!r}? " if close else ""
    return f"{name!r} is not a check of this subtask; {hint}(it has: {', '.join(names)})"


# ── names that do not exist ──────────────────────────────────────────────────


def _unknown(choice: _config.ChecksChoice, index: Mapping[str, Check]) -> Iterator[str]:
    """What is wrong with each name that the index does not have, and its fix."""
    for key, names in (("use", choice.use), ("off", choice.off)):
        for name in names:
            if name not in index:
                yield _unknown_check(f"{WHERE} {key}", name, index)
    for key in choice.not_applicable:
        name, point = key.split(".")
        where = f"{_config.CONFIG_FILE} [checks.not_applicable] {key!r}"
        if name not in index:
            yield _unknown_check(where, name, index)
        elif point not in index[name].points:
            yield _unknown_point(where, point, index[name])


def _unknown_check(where: str, name: str, index: Mapping[str, Check]) -> str:
    renamed = next((check.name for check in index.values() if name in check.formerly), None)
    if renamed:
        return f"{where}: {name!r} is now {renamed!r}; write the new name there"
    if not index:
        return f"{where}: unknown check {name!r}; the toolkit has no checks yet: remove it"
    return f"{where}: unknown check {name!r}; {_fix(name, index)}"


def _unknown_point(where: str, point: str, check: Check) -> str:
    if not check.points:
        return f"{where}: unknown point {point!r}; {check.name!r} has no points: remove it"
    return f"{where}: unknown point {point!r}; {_fix(point, check.points)}"


def _fix(name: str, available: Iterable[str]) -> str:
    names = sorted(available)
    close = difflib.get_close_matches(name, names, n=1)
    hint = f"did you mean {close[0]!r}? " if close else ""
    return f"{hint}Correct it there or remove it (available: {', '.join(names)})"


# ── make check ───────────────────────────────────────────────────────────────


def _title() -> None:
    print(f"\n── Checks ({WHERE}) " + "─" * 23)


def _report(choice: _config.ChecksChoice, index: Mapping[str, Check]) -> None:
    for warning in _unknown(choice, index):
        say("WARN", warning)
    for name in choice.off:
        if name in index and not index[name].base:
            say("WARN", f"{WHERE} off: {name!r} is not a base check, it is not in use: remove it")
    in_use = _in_use(choice, index)
    base = ", ".join(check.name for check in in_use if check.base) or "none"
    chosen = ", ".join(check.name for check in in_use if not check.base) or "none"
    say("OK", f"base: {base}; chosen: {chosen}")
    if off := [name for name in choice.off if name in index and index[name].base]:
        print(f"        off: {', '.join(off)}")
    for check in index.values():
        for point, reason in _applied(check, choice.not_applicable).not_applicable.items():
            print(f"        not applicable: {check.name}.{point} ({reason})")


def _selection(root: Path) -> _config.ChecksChoice | None:
    """[checks]; None without it or with a harness.toml that cannot be read (its section is
    unknown). Raises ChecksError."""
    try:
        return _config.load_checks(root)
    except _config.ChecksError:
        raise
    except _config.ConfigError:
        return None


def check(root: Path, index_path: Path = INDEX) -> int:
    try:
        choice = _selection(root)
        if choice is None:
            return 0
        _title()
        _report(choice, load_index(index_path))
    except _config.ChecksError as exc:
        _title()
        say("FAIL", str(exc))
        return 1
    except IndexFormatError as exc:
        say("WARN", f"the checks cannot be verified, the toolkit's index is wrong: {exc}")
    return 0


def main(argv: list[str]) -> int:
    match argv:
        case ["check"]:
            return check(Path.cwd())
        case ["for", item_id]:
            return print_for(Path.cwd(), item_id)
        case ["gate", gate, item_id] if gate in (PLAN_GATE, CODE_GATE, *OWNER_GATES):
            return print_gate(Path.cwd(), gate, item_id)
    print(
        "usage: _checks.py check | for <N.M.K|ISS-n.k> | gate <plan|code|task|issue> <id>",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
