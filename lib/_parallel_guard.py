"""What a live pair of parallel lines forbids to Claude in its own clone (parallel design,
steps 8b and 8d, §4.3). A library of _guard.py, which owns the hooks and the shell analysis:
here is only what depends on the pair, and nothing here imports _guard.

  look(root)       the clone, when it keeps marks of the harness from an `origin`: its copy
                   of a claim or of the registry (refs/harness/*), or the ledger. Otherwise
                   None, and then the guards answer exactly as without this module
  Clone.other      8b: the other worktree a path is in. Claude reads there, and that is all
  Clone.record     8d: whether a path is one of the pair's records (refs, claims, tokens,
                   ledger), which only the harness writes
  Clone.parked     §4.3: the files in conflict of the merge that `parallel-update` left
  judge, judge_git the same two rules for a command, by what it runs and where

Offline: a pair is live while the clone keeps its copy of the registry (`registry.CACHE`),
which every harness step that reads origin updates or deletes. No answer of git is taken
for "no pair": once there are marks, a git that fails raises, and the guard blocks.

The state of a parked merge is `git rev-parse --git-path harness-parallel-merge`, JSON,
written by `parallel-update` (step 10) and by nobody else:
  {"v": 1, "head": "<oid>", "merge_head": "<oid>",
   "paths": {"<path from the top of the worktree>": {"base"|"ours"|"theirs": "<oid>"}}}
`paths` is what `unmerged()` gives right after the merge stopped.

Next to it, `harness-parallel-merging` says which merge `parallel-update` is making, and
the tree it left with everything it solved alone (`tree`, "" until then), without the files
in conflict: {"v": 1, "head": "<oid>", "merge_head": "<oid>", "tree": "<oid>"}.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Container, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

import _parallel_ledger as ledger
import _parallel_registry as registry

MERGE_STATE = "harness-parallel-merge"
MERGE_LEFT = "harness-parallel-merging"
MERGE_VERSION = 1
MAIN = "refs/remotes/origin/main"
RE_OID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
HARNESS_REFS = "refs/harness/"
CLAIM_TAGS = "refs/tags/claim/"

MSG_OTHER = (
    "BLOCKED: '{target}' reaches another worktree of this repository ({worktree}), where the "
    "other line of the pair works. Claude only reads there (cat, grep, diff, git -C … "
    "log/diff/show/status): it never writes, deletes or runs anything on it. Work in this "
    "worktree; what the other line needs is done in its own session or by the human. If this "
    "command does not touch it, run it on its own, with literal paths and without a `cd` there."
)
MSG_RECORD = (
    "BLOCKED: '{target}' reaches the records of the parallel lines (refs/harness/*, the "
    "claim/* tags, their tokens, progress/parallel.json): only the harness writes them. Use "
    "make parallel-* for the pair and ./harness/review_with_codex.sh pr <id> to publish, or "
    "ask the human. Reading them is fine (git ls-remote, git show). To push, name the "
    "branch: no --all, --mirror, --tags or refs/*."
)
MSG_PARKED = (
    "BLOCKED: a merge of the pair is half done: until it ends Claude writes only its files in "
    "conflict, with the Edit/Write tools ('{target}' is not one, or not that way):\n{files}\n"
    "Write each resolution the human chose, then make parallel-update SHOW=1; the harness "
    "makes the merge commit (make parallel-update APPROVED=<print>), and only the human undoes "
    "the merge."
)
MSG_UNPARKED = (
    "There is a merge in progress, but {why}, so no file in conflict is opened by it: run "
    "make parallel-update again (the human may first undo it with git merge --abort)."
)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, errors="replace", check=False
    )


def _asked(root: Path, *args: str) -> str:
    res = _git(root, *args)
    if res.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {res.stderr.strip()}")
    return res.stdout


def _real(raw: str, base: Path) -> Path:
    return Path(os.path.realpath(base / os.path.expanduser(raw)))


# ── the clone ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Parked:
    """A merge of the pair that stopped: the files Claude may write, from the top."""

    paths: frozenset[str] = frozenset()
    why: str = ""  # why a merge in progress is not that one


@dataclass(frozen=True)
class Clone:
    root: Path  # the project
    top: Path  # its worktree
    git_dir: Path
    common: Path  # the git dir all the worktrees share
    paired: bool  # the copy of the registry is here
    marked: bool  # that one, or the copy of a claim
    trees: tuple[Path, ...] = ()  # the other worktrees
    others: tuple[Path, ...] = ()  # those and their git dirs
    branches: frozenset[str] = frozenset()  # the refs they have checked out

    def other(self, path: Path, destructive: bool = False) -> Path | None:
        """The other worktree (or its git dir) that has the resolved <path>; for a removal
        or a replacement, also one that <path> contains."""
        if not self.paired:
            return None
        holds = [a for a in (self.top, self.git_dir, *self.others) if path.is_relative_to(a)]
        deepest = max(holds, key=lambda a: len(a.parts), default=None)
        if deepest is not None and deepest in self.others:
            return deepest
        below = (a for a in self.others if a.is_relative_to(path))
        return next(below, None) if destructive else None

    def under(self, path: Path) -> Path | None:
        """The other worktree that a tool that walks down from <path> would reach."""
        return self.other(path) or next((t for t in self.trees if t.is_relative_to(path)), None)

    def knows(self, path: Path) -> bool:
        """<path> is in this clone, in any of its worktrees."""
        return any(path.is_relative_to(a) for a in (self.top, self.common, *self.others))

    def record(self, path: Path, destructive: bool = False) -> bool:
        if path in (self.root / ledger.PATH, self.root / f"{ledger.PATH}.tmp"):
            return True
        if not self.marked:
            return False
        if path.name.startswith(("harness-parallel", "harness-claim")) and (
            path.parent in (self.common, self.git_dir)
            or path.parent.parent == self.common / "worktrees"
        ):
            return True
        trees = [self.common / "refs/harness", self.common / "refs/tags/claim"]
        if self.paired:
            trees += [self.common / n for n in ("packed-refs", "reftable", "config")]
        return any(
            path.is_relative_to(t) or (destructive and t.is_relative_to(path)) for t in trees
        )

    def mentioned(self, text: str, cwds: Iterable[Path]) -> Path | None:
        """The other worktree that <text> names, by any path in it seen from <cwds>, or by
        asking git where the worktrees are."""
        if not self.paired or not self.others:
            return None
        if RE_ASKS_WORKTREES.search(text):
            return self.others[0]
        words = {w for w in RE_NOT_PATH.split(text) if w and "$" not in w and len(w) < 1024}
        words |= {w[2:] for w in words if re.match(r"-[A-Za-z].", w)}  # `-C../b`
        for base in dict.fromkeys(cwds):
            for word in words:
                if found := self.other(_real(word, base)):
                    return found
        spelled = text.replace("\\ ", " ")  # a path with spaces is not one word
        for area in self.others:
            names = [n for n in (area.name, str(area)) if RE_NOT_PATH.search(n)]
            if any(n in spelled for n in names):
                return area
        return None

    def beside(self, raw: str, cwds: Iterable[Path], destructive: bool) -> Path | None:
        """The other worktree that an unresolved <raw> (`../$NAME`) may stand for: what is
        written before the variable leads to its directory."""
        head = re.split(r"[$`]", raw.replace('"', "").replace("'", ""), maxsplit=1)[0]
        folder, slash, start = head.rpartition("/")
        if not self.paired or not slash:
            return None
        for base in cwds:
            place = _real(folder or "/", base)
            if place.is_relative_to(self.top) and not destructive:
                continue
            for area in self.others:
                if area.parent == place and area.name.startswith(start):
                    return area
        return None

    def parked(self) -> Parked | None:
        """The merge of the pair that is stopped here; None when there is no merge or it
        has no saved state. `why` says what does not match: then it opens nothing."""
        state = self.git_dir / MERGE_STATE
        heads = self.git_dir / "MERGE_HEAD"
        if not self.paired or not heads.is_file() or not state.is_file():
            return None
        try:
            head, theirs, paths = _parse_state(state.read_text("utf-8"))
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
            return Parked(why=f"its saved state cannot be read ({exc})")
        if heads.read_text("utf-8").split() != [theirs]:
            return Parked(why="it is not the merge that was saved")
        if _asked(self.top, "rev-parse", "HEAD").strip() != head:
            return Parked(why="HEAD moved since it was saved")
        now = unmerged(self.top)
        if any(paths.get(path) != oids for path, oids in now.items()):
            return Parked(why="its conflicts are not the ones that were saved")
        return Parked(frozenset(paths))

    def conflict(self, path: Path, parked: Parked) -> bool:
        return path.is_relative_to(self.top) and (
            path.relative_to(self.top).as_posix() in parked.paths
        )


def look(root: Path) -> Clone | None:
    listed = _git(root, "for-each-ref", "--format=%(refname)", "refs/harness")
    if listed.returncode != 0:
        if _git(root, "rev-parse", "--git-dir").returncode != 0:
            return None  # not a repository
        raise RuntimeError(f"git for-each-ref failed: {listed.stderr.strip()}")
    refs = listed.stdout.split()
    if not refs and not os.path.lexists(root / ledger.PATH):
        return None
    if "origin" not in _asked(root, "remote").split():
        return None
    top, git_dir, common = (
        Path(os.path.realpath(line))
        for line in _asked(
            root, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-dir",
            "--git-common-dir",
        ).splitlines()
    )  # fmt: skip
    paired = registry.CACHE in refs
    clone = Clone(root, top, git_dir, common, paired, bool(refs))
    return _with_others(clone) if paired else clone


def _with_others(clone: Clone) -> Clone:
    tops: list[Path] = []
    branches: list[str] = []
    for entry in _asked(clone.root, "worktree", "list", "--porcelain", "-z").split("\0\0"):
        rows = dict(row.partition(" ")[::2] for row in entry.split("\0") if row)
        if "worktree" not in rows:
            continue
        top = Path(os.path.realpath(rows["worktree"]))
        if top != clone.top:
            tops.append(top)
            branches.append(rows.get("branch", ""))
    dirs = [d for d in (clone.common / "worktrees").glob("*") if d != clone.git_dir]
    if clone.git_dir != clone.common:
        dirs.append(clone.common)  # the main checkout's; this worktree's own is inside
    return Clone(
        clone.root, clone.top, clone.git_dir, clone.common, True, True,
        tuple(tops), (*tops, *dirs), frozenset(filter(None, branches)),
    )  # fmt: skip


def unmerged(top: Path) -> dict[str, dict[str, str]]:
    """path -> {base|ours|theirs: oid} of the index of the worktree <top>."""
    sides = {"1": "base", "2": "ours", "3": "theirs"}
    found: dict[str, dict[str, str]] = {}
    for row in filter(None, _asked(top, "ls-files", "-u", "-z").split("\0")):
        meta, _, path = row.partition("\t")
        _, oid, stage = meta.split()
        found.setdefault(path, {})[sides[stage]] = oid
    return found


def _parse_state(text: str) -> tuple[str, str, dict[str, dict[str, str]]]:
    data = json.loads(text)
    if not isinstance(data, dict) or set(data) != {"v", "head", "merge_head", "paths"}:
        raise ValueError("it is not a saved merge")
    if data["v"] != MERGE_VERSION:
        raise ValueError(f"version {data['v']!r}")
    paths = data["paths"]
    if not isinstance(paths, dict) or not paths:
        raise ValueError("no paths")
    if not all(isinstance(oids, dict) for oids in paths.values()):
        raise ValueError("bad paths")
    return str(data["head"]), str(data["merge_head"]), paths


@dataclass(frozen=True)
class Left:
    """The merge that `parallel-update` is making, and what it left solved."""

    head: str
    merge_head: str
    tree: str = ""  # without the files in conflict; "" until everything else is solved


def parse_left(text: str) -> Left:
    data = json.loads(text)
    if not isinstance(data, dict) or set(data) != {"v", "head", "merge_head", "tree"}:
        raise ValueError("it is not a merge of the pair")
    if data["v"] != MERGE_VERSION:
        raise ValueError(f"version {data['v']!r}")
    oids = [str(data[name]) for name in ("head", "merge_head", "tree")]
    if not all(RE_OID.fullmatch(oid) for oid in oids[:2] + [o for o in oids[2:] if o]):
        raise ValueError("bad object ids")
    return Left(*oids)


def left_by_merge(clone: Clone) -> tuple[str, frozenset[str]] | None:
    """(the tree that the stopped merge of the pair left, its files in conflict), None
    unless both files are about the merge of origin/main that is stopped here now."""
    parked = clone.parked()
    if parked is None or parked.why:
        return None
    try:
        left = parse_left((clone.git_dir / MERGE_LEFT).read_text("utf-8"))
    except (OSError, ValueError, TypeError, RecursionError):
        return None
    now = (_asked(clone.top, "rev-parse", name).strip() for name in ("HEAD", "MERGE_HEAD"))
    if not left.tree or (left.head, left.merge_head) != tuple(now):
        return None
    if _git(clone.top, "cat-file", "-e", f"{left.tree}^{{tree}}").returncode != 0:
        return None
    in_main = _git(clone.top, "merge-base", "--is-ancestor", left.merge_head, MAIN)
    return (left.tree, parked.paths) if in_main.returncode == 0 else None


# ── a command ────────────────────────────────────────────────────────────────

RE_NOT_PATH = re.compile(r"[\s'\"`=;|&()<>,:\[\]{}]+")
RE_ASKS_WORKTREES = re.compile(r"\bworktree\s+list\b|--git-common-dir\b")
# Shell words that introduce a command (`then rm x`): the command is what follows.
KEYWORDS = frozenset({"if", "then", "elif", "else", "while", "until", "do", "{", "!"})
# Commands that change nothing: builtins, shell syntax and readers.
READERS = frozenset(
    {
        "cd", "pushd", "popd", "pwd", "dirs", "true", "false", ":", "test", "[", "[[", "echo",
        "printf", "export", "declare", "typeset", "local", "readonly", "unset", "read", "set",
        "shift", "exit", "return", "break", "continue", "wait", "sleep", "for", "select",
        "case", "in", "done", "fi", "esac", "}", "type", "which", "command", "env", "date",
        "seq", "expr", "xargs", "cat", "tac", "nl", "less", "more", "head", "tail", "grep", "egrep",
        "fgrep", "rg", "ls", "tree", "stat", "file", "wc", "cut", "tr", "sort", "comm",
        "join", "paste", "column", "fold", "rev", "jq", "yq", "od", "hexdump", "strings",
        "diff", "cmp", "basename", "dirname", "realpath", "readlink", "du", "df", "find", "fd",
        "md5sum", "sha1sum", "sha256sum", "cksum",
    }
)  # fmt: skip
# Options with which a reader writes a file or runs a command.
WRITING_OPTIONS: dict[str, tuple[str, ...]] = {
    "yq": ("-i", "--in"),
    "fd": ("-x", "-X", "--exec"),
    "rg": ("--pre",),
    "find": ("-fprint", "-fls"),
}
# The option that names a file to write: short, long, and the flags it may be glued to.
OUTPUT_OPTIONS: dict[str, tuple[str, str, str]] = {
    "sort": ("-o", "--output", "bcCdfghiMmnRrsuVz"),
    "tree": ("-o", "--output", "adfilpsughDFNACSrtcUvxJX"),
    "curl": ("-o", "--output", "fsSLkgjiIvN#0"),
    "wget": ("-O", "--output-document", "qvcSN"),
}
EDITORS = frozenset({"vi", "vim", "nvim", "ex", "ed", "nano", "emacs", "micro"})
EDITOR_VALUES = frozenset({"-c", "-S", "-u", "--cmd", "--eval", "-l", "--load"})
UV_VALUES = frozenset(
    {"--directory", "--project", "--config-file", "--cache-dir", "--color", "--allow-insecure-host"}
)
PACKAGE_RUNNERS = ("npx", "bunx", "uvx", "pipx", "npm", "pnpm", "yarn")
# Tools that rewrite files in place, and the words that make them (none: always).
FORMATTERS: dict[str, frozenset[str]] = {
    "ruff": frozenset({"format", "--fix"}),
    "black": frozenset(),
    "isort": frozenset(),
    "autopep8": frozenset({"-i", "--in-place"}),
    "yapf": frozenset({"-i", "--in-place"}),
    "prettier": frozenset({"-w", "--write"}),
    "gofmt": frozenset({"-w"}),
    "clang-format": frozenset({"-i"}),
}
RE_AWK = re.compile(r"[gmn]?awk")
# awk and sed read, unless their script writes a file or runs a command.
RE_WRITING_SCRIPT = {
    "awk": re.compile(r"\bprintf?\b[^;}]*>\s*[\"(a-zA-Z]|\|\s*[\"(&a-zA-Z]|\bsystem\s*\(|inplace"),
    "sed": re.compile(r"(?:^|[^\\\w])[wWe]\s+\S|/[gIpm\d]*(?:w\s+\S|e\s*$)"),
}
# The files of the records, in a target that is not resolved.
RE_RECORD_FILE = re.compile(r"refs/harness|refs/tags/claim|packed-refs|harness-(?:parallel|claim)")
RE_PYTHON = re.compile(r"python[0-9.]*")
# Code that starts a program or moves elsewhere: its writes cannot be told from its calls.
RE_RUNS = re.compile(
    r"\b(?:chdir|runpy|exec\w*|subprocess|system|popen|Popen|spawn\w*|pty|eval|sh)\b|`"
)
RE_NAMES_RECORD = re.compile(
    r"refs/harness\b|(?<![\w./-])harness/(?:parallel|claim|cache)\b|\bclaim/(?:ISS-|task-)"
)
RE_WRITES_REFS = re.compile(r"\b(?:push|send-pack|update-ref|symbolic-ref|tag|fetch|pull)\b")
RE_PUSHES_ALL = re.compile(r"\bpush\b[^\n]{0,80}(?:--(?:all|branches|tags|follow-tags)\b)")
RE_MIRRORS = re.compile(r"\bpush\b[^\n]{0,80}(?:--mirror\b|refs/\*)")
RE_LOADS_WRITER = re.compile(
    r"(?:\bimport|\bfrom|__import__\(|import_module\()[\s\w.,'\"]*"
    r"\b_parallel_(?:registry|pair|task|ledger|publish)\b"
)
RE_API_WRITES = re.compile(
    r"(?:^|\s)(?:-X|--method|--request)[\s=]*(?!GET\b)\w|(?:^|\s)(?:-[fFdT]|--(?:raw-)?field"
    r"|--input|--data\S*|--json|--upload-file)\b"
)


RE_QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", re.DOTALL)
# `||`, `&`, blocks, functions and here-docs: what runs after a `cd` there is not followed.
RE_BRANCHES = re.compile(
    r"\|\||<<|(?<![&><])&(?![&>\d])|(?:^|[\s;&|(])(?:if|for|while|until|case|select|function|do"
    r"|\{)(?=\s)|\(\s*\)"
)
RE_CD = re.compile(r"(?:cd|pushd|popd)(?:\s|$)")


def sure_cd(line: str) -> bool:
    """Every `cd` of <line> has run when a later command does: none comes after a command
    that may fail (`x && cd y; z`), in a branch or in the background."""
    text = RE_QUOTED.sub("q", line)
    if RE_BRANCHES.search(text):
        return False
    statements = [
        [part.strip(" \t()") for part in statement.split("&&")]
        for statement in re.split(r"[;\n]", text)
        if statement.strip()
    ]
    if any("|" in part and re.search(r"\bcd\b", part) for parts in statements for part in parts):
        return False  # a pipeline runs it in a subshell
    for parts in statements[:-1]:
        moves = [RE_CD.match(part) is not None for part in parts]
        if moves != sorted(moves, reverse=True):
            return False
    return True


@dataclass(frozen=True)
class Call:
    """One simple command, as _guard's analyser reads it."""

    words: Sequence[str]
    cwds: tuple[Path, ...]  # where it may run: the shell's directory and those it was in
    line: str  # the whole call: what an unresolved word is judged by
    wrappers: Sequence[str] = ()  # `env -C DIR`, `X=y` before it
    dynamic: frozenset[str] = frozenset()  # words with an unresolved part
    lost: bool = False  # after a `cd` to an unresolved directory
    appended: bool = False  # xargs or find -exec add operands
    stdin: Sequence[str] = ()
    env: Mapping[str, str | None] = field(default_factory=dict)  # the shell's variables
    checked: bool = False  # _guard checks each of its targets as a path
    nested: bool = False  # a shell string, whose commands are judged one by one
    runs: tuple[str, bool] | None = None  # (code or command line it runs, is a line)
    script: str | None = None  # the script file an interpreter or a shell runs

    @property
    def name(self) -> str:
        return os.path.basename(self.words[0])

    @property
    def args(self) -> Sequence[str]:
        return self.words[1:]


def judge(clone: Clone, call: Call) -> str | None:
    """Why Claude may not run this command (any but git), or None."""
    if _reaches_records(clone, call):
        return MSG_RECORD.format(target=_shown(call.words))
    where = _acts_on(clone, call)
    return _other(call, where) if where else None


def _shown(words: Sequence[str]) -> str:
    text = " ".join(words)
    return text if len(text) <= 80 else f"{text[:77]}..."


def _other(call: Call, where: Path) -> str:
    return MSG_OTHER.format(target=_shown(call.words), worktree=where)


def _reaches_records(clone: Clone, call: Call) -> bool:
    if not clone.marked:
        return False
    text = " ".join(call.args)
    if call.name in ("gh", "curl"):
        return bool(RE_NAMES_RECORD.search(text.replace("/git/", " "))) and bool(
            RE_API_WRITES.search(text)
        )
    if _formats_ledger(clone, call) or _links_record(clone, call):
        return True
    if any(os.path.basename(w) == "_parallel_publish.py" for w in call.words):
        return "drop" in call.args and "none" in call.args  # a person looked at GitHub
    piped = _takes_code(call) and not call.stdin and not call.nested and not call.runs
    if piped and code_writes_records(clone, call.line, line=True):
        return True  # `echo '…' | sh`
    return call.runs is not None and code_writes_records(clone, *call.runs)


def code_writes_records(clone: Clone, text: str, line: bool = False) -> bool:
    """Code (or a command <line> the guard does not parse) that pushes or moves a record, or
    loads a module of the harness that does."""
    if not clone.marked:
        return False
    if RE_LOADS_WRITER.search(text):
        return True
    names = RE_NAMES_RECORD.search(text) and RE_WRITES_REFS.search(text)
    several = RE_MIRRORS.search(text) or (clone.paired and RE_PUSHES_ALL.search(text))
    return bool((names or several) and (line or RE_RUNS.search(text)))


def code_acts_on(clone: Clone, text: str, cwds: Iterable[Path]) -> Path | None:
    """The other worktree that code names, when it may do more there than open files."""
    return clone.mentioned(text, cwds) if RE_RUNS.search(text) else None


def _acts_on(clone: Clone, call: Call) -> Path | None:
    """The other worktree this command would change or run something on."""
    if not clone.paired:
        return None
    program = _program(clone, call)
    if program or call.nested:
        return program or _wrapped(clone, call)
    if _reads(call):
        return None
    if call.checked:
        found = _links(clone, call) or _walks(clone, call)
        return found or (_named(clone, call) if call.appended else None)
    moved = _wrapped(clone, call) or _stands_on(clone, call)
    return moved or _reaches_down(clone, call, rewritten(call)) or _runs_on(clone, call)


def _program(clone: Clone, call: Call) -> Path | None:
    """The command itself is a program of the other worktree."""
    program = call.words[0]
    if "/" not in program or program in call.dynamic:
        return None
    found = (clone.other(_real(program, base)) for base in call.cwds)
    return next(filter(None, found), None)


def _wrapped(clone: Clone, call: Call) -> Path | None:
    """`env -C ../b …`, `X=../b …`: what comes before the command sends it there."""
    return clone.mentioned(" ".join(call.wrappers), call.cwds)


def _runs_on(clone: Clone, call: Call) -> Path | None:
    if _harness_command(call):
        return None
    if not _takes_code(call):
        return _named(clone, call)
    if "-c" in call.args or call.stdin:  # python: _guard checks each file it opens
        code = "\n".join([" ".join(call.args), *call.stdin])
        if RE_PYTHON.fullmatch(call.name):
            return code_acts_on(clone, code, call.cwds)
        return clone.mentioned(code, call.cwds)
    return clone.mentioned(call.line, call.cwds)  # code from a pipe


def _takes_code(call: Call) -> bool:
    """A shell or python with no script file: its code is on the line."""
    shell = call.name in ("sh", "bash", "zsh", "dash", "ksh")
    python = RE_PYTHON.fullmatch(call.name) and not any(a.startswith("-m") for a in call.args)
    return call.script is None and bool(shell or python)


def uv_run(words: list[str], valued: Container[str]) -> list[str]:
    """`uv --directory D run X` as `uv run --directory D X`, the form the guard parses."""
    at = next((n for n, w in enumerate(words) if os.path.basename(w) == "uv"), len(words))
    kept, i = [], at + 1
    while i < len(words) and words[i].startswith("-"):
        step = 2 if words[i] in UV_VALUES else 1
        if words[i].partition("=")[0] in ("--directory", "--project"):
            kept += words[i : i + step]
        i += step
    if words[i : i + 1] != ["run"]:
        return words
    rest = words[i + 1 :]
    while len(rest) > 1 and rest[0].startswith("-"):  # up to X
        package = rest[0] in ("-P", "--upgrade-package")
        step = 2 if package or rest[0] in valued else 1
        kept += [f"--upgrade-package={rest[1]}"] if package else rest[:step]  # one word
        rest = rest[step:]
    return [*words[: at + 1], "run", *kept, *rest]


def runs_piped_python(call: Call) -> bool:
    """`… | python3 -u`: the code comes from a pipe."""
    if not RE_PYTHON.fullmatch(call.name) or not _takes_code(call) or call.stdin:
        return False
    return not any(re.match(r"-[a-zA-Z]*[cVh]|--(?:version|help)", a) for a in call.args)


def _reads(call: Call) -> bool:
    if call.name in RE_WRITING_SCRIPT or RE_AWK.fullmatch(call.name):
        return not script_writes(call)
    if _in_out(call) is not None:
        return True  # but for its `outputs`
    writing = WRITING_OPTIONS.get(call.name, ())
    return call.name in READERS and not (writing and any(a.startswith(writing) for a in call.args))


def _stands_on(clone: Clone, call: Call) -> Path | None:
    """The command runs, or may run, from the other worktree."""
    for cwd in call.cwds:
        if found := clone.other(cwd):
            return found
    return clone.mentioned(call.line, call.cwds) if call.lost else None


def _named(clone: Clone, call: Call) -> Path | None:
    """The other worktree its arguments name; an unresolved one is judged by the line."""
    unsure = call.appended or any(w in call.dynamic for w in call.words)
    return clone.mentioned(call.line if unsure else " ".join(call.args), call.cwds)


def _links_record(clone: Clone, call: Call) -> bool:
    """`ln progress/parallel.json x`: what is written to x reaches the record."""
    copies = call.name == "cp" and any(re.match(r"-[a-zA-Z]*l|--link", a) for a in call.args)
    if call.name != "ln" and not copies:
        return False
    names = [a for a in call.args if not a.startswith("-")]
    places = [
        _real(p, base) for p in (".", *map(os.path.dirname, names[-1:])) for base in call.cwds
    ]
    return any(clone.record(_real(name, place)) for name in names for place in places)


def _links(clone: Clone, call: Call) -> Path | None:
    """A link to a file of the other worktree: writing one writes the other."""
    short = "".join(a[1:] for a in call.args if re.match(r"-[a-zA-Z]", a))
    if call.name == "ln":
        hard = True  # a symbolic one too: what goes through it is not followed on this line
    else:
        hard = call.name == "cp" and ("l" in short or "--link" in call.args)
    if not hard:
        return None
    *sources, link = [a for a in call.args if not a.startswith("-")] or [""]
    places = [_real(p, base) for p in (link, os.path.dirname(link)) for base in call.cwds]
    # a symbolic link is relative to where it is
    found = (clone.other(_real(source, place)) for source in sources for place in places)
    return _named(clone, call) or next(filter(None, found), None)


def _walks(clone: Clone, call: Call) -> Path | None:
    """`chmod -R … ..`: a change of everything under a directory above the other one."""
    if call.name not in ("chmod", "chown", "chgrp"):
        return None
    if not any(a.startswith("--rec") or re.match(r"-[A-Za-z]*R", a) for a in call.args):
        return None
    return _reaches_down(clone, call, [a for a in call.args if not a.startswith("-")])


def _reaches_down(clone: Clone, call: Call, targets: Sequence[str]) -> Path | None:
    found = (clone.under(_real(raw, base)) for raw in targets for base in call.cwds)
    return next(filter(None, found), None)


def rewritten(call: Call) -> list[str]:
    """What a formatter rewrites in place: its operands, or everything here."""
    words = list(call.words)
    if RE_PYTHON.fullmatch(call.name) and words[1:2] == ["-m"]:
        words = words[2:]
    if words[:1] and words[0] in PACKAGE_RUNNERS:  # `npx -y prettier …`, `pnpm exec …`
        skipped = (*PACKAGE_RUNNERS, "exec", "dlx", "run")
        while words and (words[0] in skipped or words[0].startswith("-")):
            words.pop(0)
    name, args = os.path.basename(words[0]) if words else "", words[1:]
    writes = FORMATTERS.get(name)
    if writes is None or any(a in ("--check", "--diff", "--check-only", "-c") for a in args):
        return []
    if writes and not writes.intersection(args):
        return []
    return [a for a in args if not a.startswith("-") and a not in ("format", "check")] or (
        [] if call.appended else ["."]
    )


def _in_out(call: Call) -> list[str] | None:
    """The operands of a command of the form `CMD IN OUT`; None for any other."""
    args = list(call.args)
    if call.name == "uniq":
        valued: tuple[str, ...] = ("-f", "-s", "-w")
    elif RE_PYTHON.fullmatch(call.name) and args[:2] == ["-m", "json.tool"]:
        args, valued = args[2:], ("--indent",)
    else:
        return None
    pairs = zip(["", *args], args, strict=False)
    return [a for before, a in pairs if before not in valued and (a == "-" or a[:1] != "-")]


def outputs(call: Call) -> list[str]:
    """The files that a reader or a download writes when it is told to."""
    if (operands := _in_out(call)) is not None:
        return operands[1:2]
    if call.name == "yq" and any(re.match(r"-[a-zA-Z]*i|--in-?place", a) for a in call.args):
        words = [a for a in call.args if a[:1] != "-" and a not in ("e", "ea", "eval", "eval-all")]
        return words[1:]  # past the expression
    if call.name in EDITORS:
        pairs = zip(["", *call.args], call.args, strict=False)
        return [a for before, a in pairs if a[:1] not in ("-", "+") and before not in EDITOR_VALUES]
    if call.name == "uv":
        return _uv_outputs(call)
    if call.name not in OUTPUT_OPTIONS:
        return []
    short, long, flags = OUTPUT_OPTIONS[call.name]
    args = [re.sub(rf"^-[{flags}]+{short[1]}", short, a) for a in call.args]  # `-uo F`: `-u -o F`
    found = _values(args, (short,), long) or _downloads(call.name, args)
    return [value for value in found if value != "-"]


RE_UV_UPGRADES = re.compile(r"--upgrade(?:-package)?(?:=.*)?|-U|-P.*")


def _uv_outputs(call: Call) -> list[str]:
    """The files of the project that uv writes."""
    args = list(call.args)
    moved = "".join(_values(args, ("\0",), "--directory")[:1])
    project = os.path.join(moved, *_values(args, ("\0",), "--project")[:1])
    named = [os.path.join(moved, f) for f in _values(args, ("-o",), "--output-file")]
    verbs = ("pip", "lock", "sync", "add", "remove", "export")
    verb = next((a for a in args if a in verbs), None)
    if verb in (None, "pip") or {"--check", "--dry-run"}.intersection(args):
        return named
    files = ["pyproject.toml"] if verb in ("add", "remove") else []
    if not {"--locked", "--frozen"}.intersection(args):
        files.append("uv.lock")
    return named + [os.path.join(project, f) for f in files]


def _downloads(name: str, args: Sequence[str]) -> list[str]:
    """The files of a download that takes their names from the URLs."""
    if name == "wget" and "--spider" not in args:
        folders = _values(args, ("-P",), "--directory-prefix")
    elif name == "curl" and any(re.match(r"-[a-zA-Z#]*O|--remote-name", a) for a in args):
        folders = _values(args, ("\0",), "--output-dir")
    else:
        return []
    folder = folders[0] if folders else "."
    urls = [a for a in args if not a.startswith("-") and "/" in a and a not in folders]
    names = [os.path.basename(re.split(r"[?#]", url, maxsplit=1)[0]) for url in urls]
    return [os.path.join(folder, name) for name in names] or [folder]


def script_writes(call: Call) -> bool:
    """`sed 'w F'`, `awk '{print > "F"}'`: the program on the line writes files."""
    if RE_AWK.fullmatch(call.name):
        groups = re.compile(r"\((?:[^()]|\(\))+\)")  # `print (a > b)` compares
        args = [groups.sub("()", groups.sub("()", a)) for a in call.args]
        return any(RE_WRITING_SCRIPT["awk"].search(a) for a in args)
    writes = RE_WRITING_SCRIPT.get(call.name)
    return writes is not None and any(writes.search(a) for a in call.args)


# A list of files (`git ls-files '*.json' | xargs …`) with the ledger among them.
RE_LISTS_LEDGER = re.compile(
    r"parallel\.json|\*\.(?:json\b|\{[^}]*json)|(?:^|[\s'\"/])progress(?:[/\s'\"]|$)"
    r"|\s-(?:t|-type)[ =]?json\b"
)
RE_LISTS_CONFLICTS = re.compile(
    r"\s*git diff --name-only --diff-filter=U(?: -z)?\s*\|\s*xargs\s[^|;&\n]*"
)
_ENDS = r"\s*(?:\|\s*xargs\b|\)|`|$)"  # `… | xargs X`, or the end of `$(…)`
_WHOLE = r"(?:\s+-\S+|\s+\./?(?=[\s)`]|$))*"  # options, or the directory itself
RE_LISTS_ALL = re.compile(
    rf"\b(?:git\s+ls-files|rg\s+--files){_WHOLE}{_ENDS}"
    rf"|\bfind\s+\.(?:\s+-(?:type f|print0?|not|path \S+))*{_ENDS}"
)
RE_LISTS_CHANGES = re.compile(
    rf"\bgit\s+(?:diff|show|log)\b[^|]*--name-only(?!.*\s--\s+(?!\./?(?:[\s)`]|$)))[^|]*?{_ENDS}"
)
RE_SUBSTITUTED_LIST = re.compile(r"(?:\$\(|`)\s*(?:git|rg|find|ls|fd|grep)\s")


def leaves_json(call: Call) -> bool:
    """A formatter of code: the ledger may be among its files, it does not write it."""
    return bool(rewritten(call)) and not any("prettier" in w for w in call.words)


def lists_ledger(clone: Clone, listing: str) -> bool:
    """The files that a command lists (`… | xargs`, `$(…)`) may include the ledger."""
    whole = RE_LISTS_ALL.search(listing) or RE_LISTS_CHANGES.search(listing)
    if not clone.marked or not (whole or RE_LISTS_LEDGER.search(listing)):
        return False
    return ledger.PATH.name in listing or os.path.lexists(clone.root / ledger.PATH)


def _glob(pattern: str) -> re.Pattern[str]:
    """A glob as the formatters read it: `**/` is any directory or none, `{a,b}` either."""
    known = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]", "{": "(?:", "}": ")"}
    parts = re.split(r"(\*\*/|\*\*|[*?{},])", pattern)
    depth, found = 0, ""
    for part in parts:
        depth += (part == "{") - (part == "}")
        found += "|" if part == "," and depth else known.get(part, re.escape(part))
    return re.compile(found if depth == 0 else ".*", re.DOTALL)


def git_pattern_reaches_ledger(clone: Clone, pattern: str, cwd: Path) -> bool:
    """`git restore '*.json'`: for git, `*` also crosses directories."""
    path = os.path.normpath(cwd / pattern)
    return clone.marked and fnmatchcase(str(clone.root / ledger.PATH), path)


def _formats_ledger(clone: Clone, call: Call) -> bool:
    """`prettier --write .`: it formats JSON too, in every directory below."""
    path = clone.root / ledger.PATH
    if not os.path.lexists(path) or not any("prettier" in w for w in call.words):
        return False
    for raw in rewritten(call):
        for base in call.cwds:
            whole = os.path.normpath(base / raw)
            if path.is_relative_to(_real(raw, base)) or _glob(whole).fullmatch(str(path)):
                return True
    return False


def backups(call: Call) -> list[str]:
    """The copy that `sed -i.bak F` or `cp -b F G` leaves next to the file."""
    files = [a for a in call.args if not a.startswith("-")]
    if call.name in ("cp", "mv", "install", "ln"):
        backed = any(re.match(r"-[a-zA-Z]*b|--backup", a) for a in call.args)
        return [f"{files[-1]}~"] if backed and files else []
    if call.name not in ("sed", "perl"):
        return []
    found = (re.match(r"(?:-[a-zA-Z]*i|--in-place=)(\W.*)", a) for a in call.args)
    return [f"{name}{m.group(1)}" for m in found if m for name in files]


def _values(args: Sequence[str], short: tuple[str, ...], long: str) -> list[str]:
    """The values of an option, glued (`-oF`, `--output=F`) or the next word."""
    found = []
    for arg, following in zip(args, [*args[1:], ""], strict=False):
        if arg in (*short, long):
            found.append(following)
        elif arg.startswith(f"{long}="):
            found.append(arg.partition("=")[2])
        elif arg.startswith(short) and not arg.startswith("--"):
            found.append(arg[2:])
    return [value for value in found if value]


def _harness_command(call: Call) -> bool:
    """The harness's own commands for a pair, which look after the other worktree."""
    if call.name == "make":
        return bool(call.args) and all(
            re.fullmatch(r"parallel-[a-z]+|[A-Z]+=.*", a, re.DOTALL) for a in call.args
        )
    return (call.script or call.words[0]).removeprefix("./") == "harness/session_launch.sh"


# ── git ──────────────────────────────────────────────────────────────────────

GIT_READS = frozenset(
    {
        "log", "show", "diff", "status", "blame", "annotate", "ls-files", "ls-tree",
        "ls-remote", "rev-parse", "rev-list", "cat-file", "grep", "shortlog", "describe",
        "name-rev", "merge-base", "merge-tree", "for-each-ref", "show-ref", "show-branch",
        "diff-tree", "diff-index", "diff-files", "whatchanged", "range-diff", "cherry",
        "count-objects", "var", "version", "help", "check-ignore", "check-attr", "archive",
        "check-ref-format", "fsck", "verify-commit", "verify-tag",
    }
)  # fmt: skip
# Subcommands that read with these first words, or with none at all ("").
GIT_READS_WITH: dict[str, frozenset[str]] = {
    "remote": frozenset({"", "-v", "--verbose", "show", "get-url"}),
    "stash": frozenset({"list", "show"}),
    "worktree": frozenset({"list"}),
    "notes": frozenset({"", "list", "show"}),
    "submodule": frozenset({"", "status"}),
    "bundle": frozenset({"verify", "list-heads"}),
    "bisect": frozenset({"log", "view"}),
}
GIT_LISTS = re.compile(
    r"-[alrv]+|--(?:list|all|remotes|verbose|show-current|contains|no-contains|merged"
    r"|no-merged|points-at|sort|format|column|no-column|color|no-color|ignore-case)(?:=.*)?"
)
GIT_CONFIG_READS = ("--get", "--list", "-l")
GIT_LOCATION = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR")
MERGE_ENDERS = frozenset(
    {
        "commit", "reset", "switch", "stash", "merge", "rebase", "pull", "cherry-pick", "revert",
        "read-tree", "checkout-index", "commit-tree",
    }
)  # fmt: skip
REWRITERS = frozenset({"filter-branch", "filter-repo", "fast-import"})
RE_REMOTE_KEY = re.compile(r"remote\..+\.(mirror|push|fetch|url|pushurl)", re.IGNORECASE)


@dataclass(frozen=True)
class GitCall:
    call: Call
    sub: str  # past the aliases
    rest: Sequence[str]
    where: Sequence[str] | None  # -C, --git-dir, --work-tree and values; None: unresolved
    config: Mapping[str, str | None] | None  # from -c and the environment; None: unknown

    def has(self, option: str) -> bool:
        """The long <option>, or an abbreviation of it that git may take."""
        return any(len(a) > 2 and option.startswith(a) for a in self.rest)

    @property
    def operands(self) -> list[str]:
        return [a for a in self.rest if not a.startswith("-")]


def judge_git(clone: Clone, git: GitCall) -> str | None:
    """Why Claude may not run this git command, or None."""
    shown = _shown(["git", git.sub, *git.rest])
    if clone.marked and not git_reads(git.sub, git.rest) and _moves_records(clone, git):
        return MSG_RECORD.format(target=shown)
    where = _git_acts_on(clone, git) if clone.paired else None
    return MSG_OTHER.format(target=shown, worktree=where) if where else None


def git_reads(sub: str, rest: Sequence[str]) -> bool:
    """This subcommand changes no ref, index or configuration, and no file but the one of
    its --output (`git_outputs`)."""
    operands = [a for a in rest if not a.startswith("-")]
    if sub in GIT_READS_WITH:  # `git remote -v remove x` removes
        first = operands[0] if operands and sub == "remote" else rest[0] if rest else ""
        return first in GIT_READS_WITH[sub]
    if sub in ("branch", "tag"):
        return _lists(rest, operands)
    if sub == "config":
        return _reads_config(rest, operands)
    if sub == "clean":
        return git_previews(rest)
    if sub == "symbolic-ref":
        return len(operands) == 1 and not any(a.startswith(("-d", "--d")) for a in rest)
    return sub in (*GIT_READS, "format-patch") or (
        sub == "reflog" and rest[:1] not in (["expire"], ["delete"])
    )


def git_previews(rest: Sequence[str]) -> bool:
    """`git clean -n`: it only says what it would remove."""
    return any(re.match(r"-[a-df-zA-Z]*n|--dry-run$", a) for a in rest)  # `-e` takes a value


def _reads_config(rest: Sequence[str], operands: Sequence[str]) -> bool:
    if operands[:1] in (["get"], ["list"]) or any(a.startswith(GIT_CONFIG_READS) for a in rest):
        return True
    files = _values(rest, ("-f",), "--file")
    operands = [a for a in operands if a not in files]
    changes = ("--unset", "--remove", "--rename", "--edit", "-e", "--add", "--replace")
    return len(operands) == 1 and not any(a.startswith(changes) for a in rest)


def _lists(rest: Sequence[str], operands: Sequence[str]) -> bool:
    options = [a for a in rest if a.startswith("-")]
    if not all(GIT_LISTS.fullmatch(a) for a in options):
        return False
    return not operands or any(not re.fullmatch(r"-[av]+|--(?:all|verbose)", a) for a in options)


def _bases(git: GitCall) -> tuple[list[Path], list[Path]]:
    """(where git runs, past its -C; the other directories that say what it works on)."""
    bases = list(git.call.cwds)
    named: list[Path] = []
    words = [part for w in git.where or () for part in (w.split("=", 1) if w[:2] == "--" else [w])]
    for option, value in zip(words[::2], words[1::2], strict=False):
        found = [_real(value, base) for base in bases]
        if option == "-C":
            bases = found
        else:
            named += found
    located = filter(None, (git.call.env.get(name) for name in GIT_LOCATION))
    return bases, [*named, *(_real(value, base) for value in located for base in bases)]


def _places(git: GitCall) -> list[Path]:
    bases, named = _bases(git)
    return [*bases, *named]


CLONE_VALUES = frozenset(
    {
        "-b", "--branch", "--depth", "-o", "--origin", "--reference", "-c", "--config", "-j",
        "--jobs", "--filter", "--template", "--shallow-since", "--separate-git-dir",
    }
)  # fmt: skip


def _clone_folder(rest: Sequence[str]) -> list[str]:
    words = [a for before, a in zip(["", *rest], rest, strict=False) if before not in CLONE_VALUES]
    operands = [a for a in words if not a.startswith("-")]
    return operands[1:2] or [os.path.basename(a.rstrip("/")).removesuffix(".git") for a in operands]


def git_outputs(git: GitCall) -> list[tuple[str, list[Path]]]:
    """The files that git writes for a command that otherwise reads."""
    short = ("-o",) if git.sub in ("archive", "format-patch") else ("\0",)
    found = _values(git.rest, short, "--output")
    if git.sub == "format-patch":
        found += _values(git.rest, ("\0",), "--output-directory")
        if not found and not git.has("--stdout"):
            found = ["."]
    if git.sub == "bundle" and git.rest[:1] == ["create"]:
        found += [a for a in git.rest[1:] if not a.startswith("-")][:1]
    if git.sub == "checkout-index":
        found += git.operands
    if git.sub == "clone":
        found += _clone_folder(git.rest)
    if git.sub == "worktree" and git.rest[:1] == ["add"]:
        pairs = zip(git.rest, git.rest[1:], strict=False)
        values = ("-b", "-B", "--reason")
        found += [a for before, a in pairs if a[:1] != "-" and before not in values][:1]
    if git.sub == "config" and not git_reads(git.sub, git.rest):
        found += _values(git.rest, ("-f",), "--file")
    return [(raw, [_real(raw, base) for base in _bases(git)[0]]) for raw in found]


def _git_acts_on(clone: Clone, git: GitCall) -> Path | None:
    if git_reads(git.sub, git.rest):
        return None
    found = (clone.other(place) for place in _places(git))
    if where := next(filter(None, found), None):
        return where
    call = git.call
    unsure = git.where is None or any(n in call.env and not call.env[n] for n in GIT_LOCATION)
    text = " ".join([*call.wrappers, *git.rest])
    if unsure or call.lost or _unsure(git):
        text = call.line
    named = clone.mentioned(text, (*call.cwds, *_bases(git)[0]))
    return named or (clone.others[0] if clone.others and _moves_worktrees(clone, git) else None)


def _moves_worktrees(clone: Clone, git: GitCall) -> bool:
    """It names no path: a worktree by its name alone, or the branch it is on."""
    if git.sub == "worktree":
        return git.rest[:1] != ["add"]  # remove, move, lock, prune…
    moves = git.sub in ("update-ref", "symbolic-ref")
    return moves and bool(clone.branches.intersection(git.rest))


def is_commit(root: Path, name: str) -> bool:
    return _git(root, "rev-parse", "-q", "--verify", f"{name}^{{commit}}").returncode == 0


def ends_merge(git: GitCall) -> bool:
    """It would end, undo or replace a stopped merge, which the harness does."""
    if git.sub == "checkout":  # of a branch, not of files
        if git.has("--ours") or git.has("--theirs"):
            return False
        bases = _bases(git)[0]
        files = any((base / a).exists() for a in git.operands for base in bases)
        return not files and ("--" not in git.rest or git.rest[-1] == "--")
    return git.sub in MERGE_ENDERS and not git_reads(git.sub, git.rest)


# ── refs ─────────────────────────────────────────────────────────────────────


def _names(clone: Clone, name: str) -> bool:
    """<name> is, or stands for, a ref of the records: whole or without `refs/`, or a
    pattern that reaches one."""
    name = name.removeprefix("+")
    if "*" in name:
        head = name.split("*", 1)[0]
        return any(p.startswith(head) or head.startswith(p) for p in (HARNESS_REFS, CLAIM_TAGS))
    if re.match(r"(?:refs/)?(?:tags/)?claim/(?:ISS-|task-)", name):
        return True
    if name.startswith(HARNESS_REFS) or re.match(r"harness/(?:parallel|claim|cache)\b", name):
        return True
    if not name.startswith("harness/"):
        return False
    branch = _git(clone.root, "rev-parse", "-q", "--verify", f"refs/heads/{name}")
    return branch.returncode != 0


def _moves_records(clone: Clone, git: GitCall) -> bool:
    if git.where is not None and not any(clone.knows(place) for place in _places(git)):
        return bool(RE_NAMES_RECORD.search(" ".join(git.rest)))  # another repository
    rule = {
        "push": _pushes,
        "send-pack": _pushes,
        "fetch": _fetches,
        "pull": _fetches,
        "update-ref": _moves_ref,
        "symbolic-ref": _moves_ref,
        "tag": _moves_ref,
        "reset": _drops_record,
        "switch": _drops_record,
        "checkout": _drops_record,
        "branch": _drops_record,
        "checkout-index": _writes_index,
        "config": _changes_config,
        "remote": _changes_remote,
    }.get(git.sub)
    return rule(clone, git) if rule else clone.paired and git.sub in REWRITERS


def _fetches(clone: Clone, git: GitCall) -> bool:
    if any(":" in a and _names(clone, a.rsplit(":", 1)[1]) for a in git.operands):
        return True
    tags = [a for before, a in zip(git.operands, git.operands[1:], strict=False) if before == "tag"]
    if any(_names(clone, f"refs/tags/{tag}") for tag in tags):
        return True
    return _configured(clone, git, "fetch")


def _configured(clone: Clone, git: GitCall, kinds: str) -> bool:
    """Its remotes are configured so that this push or fetch reaches the records."""
    if git.config is None:
        return clone.paired
    keys = rf"^remote\..*\.({kinds})$"
    stored = _git(clone.root, "config", "--get-regexp", keys).stdout
    rows = [row.partition(" ")[::2] for row in stored.splitlines()]
    given = [(k, v) for k, v in git.config.items() if re.search(keys, k)]
    return any(_configures(clone, [k, v or ""]) for k, v in (*rows, *given))


def _changes_config(clone: Clone, git: GitCall) -> bool:
    if clone.paired and "remote.origin" in git.operands:  # --remove-section, --rename-section
        return True
    return _configures(clone, git.operands)


def _changes_remote(clone: Clone, git: GitCall) -> bool:
    """Without its origin this clone would not see the pair; a mirror sends every ref."""
    if not clone.paired:
        return False
    if git.has("--mirror") or any(a.startswith("--mirror=") for a in git.rest):
        return True
    drops = git.operands[:1] in (["remove"], ["rm"], ["rename"], ["set-url"])
    return drops and ("origin" in git.rest or _unsure(git))


def _unsure(git: GitCall) -> bool:
    return git.call.appended or any(a in git.call.dynamic for a in git.rest)


def _moves_ref(clone: Clone, git: GitCall) -> bool:
    if any(_names(clone, a) for a in git.operands):
        return True
    named = RE_NAMES_RECORD.search(git.call.line) is not None
    if git.sub == "tag":
        return named and _unsure(git)
    if git.has("--stdin") and git.call.stdin:
        return any(RE_NAMES_RECORD.search(body) or "$" in body for body in git.call.stdin)
    return (git.has("--stdin") or _unsure(git)) and (named or clone.paired)


def _writes_index(clone: Clone, git: GitCall) -> bool:
    """`git checkout-index --all`: every file of the index, the ledger too."""
    every = git.has("--all") or any(re.match(r"-[a-z]*a", a) for a in git.rest)
    return every and bool(_git(clone.root, "ls-files", "--", str(ledger.PATH)).stdout)


# The options that move a branch that exists.
FORCED_BRANCH = {
    "switch": re.compile(r"-[a-zA-Z]*C|--force-c"),
    "checkout": re.compile(r"-[a-zA-Z]*B"),
    "branch": re.compile(r"-[a-zA-Z]*f|--force$"),
}


def _replaces(git: GitCall) -> tuple[str, str] | None:
    """(what a branch says now, the commit it would be moved to), when this moves one."""
    if git.sub == "reset":
        return ("HEAD", git.operands[0]) if git.operands else None
    forced = FORCED_BRANCH.get(git.sub)
    if forced is None or not git.operands or not any(forced.match(a) for a in git.rest):
        return None
    return git.operands[0], git.operands[1] if len(git.operands) > 1 else "HEAD"


def _drops_record(clone: Clone, git: GitCall) -> bool:
    """`git reset <commit>`, `git switch -C <branch> <commit>`: to a commit without what the
    ledger of the branch says."""
    moved = _replaces(git)
    if not clone.paired or moved is None or not is_commit(clone.root, moved[1]):
        return False  # or it names a path
    here, there = (_git(clone.root, "show", f"{commit}:./{ledger.PATH}") for commit in moved)
    if here.returncode != 0:
        return False  # a new branch, or one with no ledger yet
    try:
        kept = set(ledger.parse(there.stdout)) if there.returncode == 0 else set()
        return not kept.issuperset(ledger.parse(here.stdout))
    except ledger.LedgerError:
        return here.stdout != there.stdout


def _pushes_several(clone: Clone, git: GitCall) -> bool:
    """Every branch or tag of the clone, with a record or the copy of a claim among them."""
    tags = git.has("--tags") or git.has("--follow-tags")
    if clone.paired:
        return tags or git.has("--all") or git.has("--branches")
    if not tags:
        return False
    # `git fetch --tags` brings a copy of the claims: before, or now on this line
    fetches = re.search(r"\b(?:fetch|pull)\b", git.call.line) is not None
    return fetches or bool(_git(clone.root, "for-each-ref", CLAIM_TAGS).stdout)


def _pushes(clone: Clone, git: GitCall) -> bool:
    if git.has("--mirror"):
        return True
    if _pushes_several(clone, git):
        return True
    if any(_names(clone, a.rsplit(":", 1)[-1]) for a in git.operands):
        return True
    if _unsure(git):
        deletes = git.has("--delete") or any(a == "-d" or a.startswith(":") for a in git.rest)
        if RE_NAMES_RECORD.search(git.call.line) or (clone.paired and deletes):
            return True
    return _configured(clone, git, "mirror|push")


def _configures(clone: Clone, operands: Sequence[str]) -> bool:
    """`git config <key> <value>` that makes a later push or fetch reach the records."""
    at = next((i for i, a in enumerate(operands) if RE_REMOTE_KEY.fullmatch(a)), len(operands))
    words = operands[at:]
    match = RE_REMOTE_KEY.fullmatch(words[0]) if words else None
    if match is None:
        return False
    value, kind = " ".join(words[1:]), match.group(1).lower()
    if kind == "mirror":
        return value.lower() not in ("false", "no", "off", "0")
    if kind in ("url", "pushurl"):
        return clone.paired and words[0].lower().startswith("remote.origin.")
    return _names(clone, value.rsplit(":", 1)[-1])


# ── the commit of the ledger ─────────────────────────────────────────────────

RE_LEDGER_SUBJECT = re.compile(
    rf"chore\(parallel\): pair ({registry.RE_LINE.pattern}) with ({registry.RE_LINE.pattern})"
)


def is_ledger_change(subject: str, before: str, after: str) -> bool:
    """What `_parallel_ledger.commit` writes: the record of one line, and nothing else."""
    match = RE_LEDGER_SUBJECT.fullmatch(subject)
    if match is None:
        return False
    try:
        old = set(ledger.parse(before)) if before else set()
        new = set(ledger.parse(after))
    except ledger.LedgerError:
        return False
    line = match.group(1)
    mine = [r for r in new if r.line == line]
    rest = {r for r in new if r.line != line}
    if any((r.line, r.attempt) == (o.line, o.attempt) for r in mine for o in old):
        return False  # an attempt is written once
    return (
        [r.other for r in mine] == [match.group(2)]
        and after == ledger.render(new)
        and (rest == {r for r in old if r.line != line})
    )
