#!/usr/bin/env python3
"""The Bash hook: the guard of writes (_guard.py) and then the guard of reads, which keeps
the checks of codex/checks/ for Codex (Track 2, D4; the paths are in _read_guard.py).

Usage: python3 _bash_guard.py   PreToolUse (Bash, and so Monitor); hook JSON on stdin

Best effort, like the guard of writes, whose walk of a line it uses. A command is refused if
it names the folder, if a word of it leads there (links, `cd`, variables, globs, nested
shells), or if it reads all that is below a folder above it. In doubt it refuses only a line
that has to do with the toolkit: the reads of the project go on as before.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

if __name__ == "__main__":  # first: see lib/__pycache__
    sys.pycache_prefix = None

import _guard
import _shell
from _read_guard import (
    CHECKS,
    CODEX_HOMES,
    GATE_SESSION,
    MAX_SPELLINGS,
    PATTERN,
    ROOT,
    TOOLKIT,
    Closed,
    above,
    above_a_link,
    call_of,
    closed,
    is_toolkit,
    real,
    run_hook,
    spellings,
    walk,
    whole,
)

# The folder named in a line, quotes and backslashes taken out: codex/checks, codex/./checks,
# codex/{checks,x}. Not codex/spec-checks.md nor codex/../lib/_checks.py. The same for the
# sessions in the home of Codex: ~/.codex/sessions, ${CODEX_HOME:-~/.codex}/sessions. A database
# counts only there: a project may have its own in a .codex.
IN_BRACES = r"(?:[^\s/;|&]*[^\s/;|&\w.-])?"
CODEX_HOME = r"(?:\.codex|CODEX_HOME)"
HOMES = "|".join(
    re.escape(str(home)) for home in {*CODEX_HOMES, Path(os.path.expanduser("~/.codex"))}
)
IN_HOME = rf"(?:(?:~|HOME\}}?)/\.codex|CODEX_HOME|{HOMES})"
RE_NAMED = re.compile(
    rf"codex/[/.]*{IN_BRACES}checks(?![\w.-])|{GATE_SESSION}(?:plan|code)\."
    rf"|{CODEX_HOME}[^\s/;|&\w.-]*/[/.]*{IN_BRACES}(?:archived_)?sessions(?![\w.-])"
    rf"|{IN_HOME}[^\s/;|&\w.-]*/[/.]*[^\s/;|&]*\.sqlite",
    re.IGNORECASE,
)
RE_QUOTING = re.compile(r"['\"\\]")
RE_JOINED = re.compile(r"codex['\",/\s]+checks\b")  # join("codex", "checks") in a script
# Path.home() / ".codex" / "sessions"
RE_JOINED_HOME = re.compile(rf"{CODEX_HOME}['\",/\s\])}}]+(?:archived_)?sessions\b")
# In code given on the line, each of the two names as a part of a path: "codex", 'checks/x'.
RE_PARTS = tuple(re.compile(rf"(?<=['\"/]){name}(?=['\"/])") for name in CHECKS)
RE_CODE_WORD = re.compile(r"[\w.~*?\[\]{}/-]+")  # in code: what may be a path, if it has a /
# The toolkit or its codex/ whole, in code: nothing deeper after it.
RE_WHOLE = re.compile(
    r"(?:\.harness/toolkit|\.claude/codex|" + re.escape(str(TOOLKIT)) + r")"
    r"(?:/codex)?/*(?![\w/-]|\.\w)"
)
# The same for the home of Codex, unless the code joins it to the name of something else that is
# in it: `/ "config.toml"`. Any other '.codex' may be the folder of a project, so it counts only
# in code that looks for the home of the user.
JOINED_TO = (
    r"(?:(?:['\"\])\s]|\.(?:expanduser|resolve|absolute)\(\))*(?:/|\.joinpath\()"
    r"|['\"][\])]*\s*\+|['\"]\]?\s*,)\s*['\"]/*"
    r"(?!(?:archived_)?sessions\b|[^'\"]*\.sqlite)\.?\w[\w/-]*(?:\.\w+)*['\"]"
)
RE_WHOLE_HOME = re.compile(rf"{IN_HOME}(?![\w-]|/+[\w.-]|\.\w)(?!/*{JOINED_TO})")
RE_BARE_HOME = re.compile(
    rf"(?<=['\"/])\.codex(?=/*['\"])(?!/*{JOINED_TO})|(?<=['\"/])\.codex/+"
    r"(?:[^'\"/]*(?:\.sqlite|[*?\[])|[^'\"]*\.\.)"
)
RE_USER_HOME = re.compile(r"home\b|HOME\b|~|pw_dir")
# The line may have taken the path of the toolkit from one of its links.
RE_HINT = re.compile(
    r"toolkit|\.claude/codex|(?<![\w/.-])(?:\./)?harness/*(?![\w/.-])|harness/\.\.|"
    + re.escape(str(TOOLKIT))
)
RE_HINT_HOME = re.compile(rf"/\.codex(?![\w-])|CODEX_HOME|{HOMES}")
# ${CODEX_HOME:-$HOME/.codex}: the usual way to write it.
RE_HOME_OR = re.compile(r"\$\{CODEX_HOME:?[-=]((?:[^{}]|\$\{\w+\})*)\}")
# Something takes the names that a command prints: `| xargs`, `$(…)`, `while read`.
RE_FEEDS = re.compile(r"\b(?:xargs|parallel|while|for|read|mapfile|readarray)\b|\$\(|`|<\(")

# The shell lets a `*` take hidden names.
RE_DOTS = re.compile(r"dotglob|glob_?dots", re.IGNORECASE)
MAX_WORD = 4096  # a longer word is no path
MAX_PLACES = 64  # directories one line may be in

# `for s in a b`: inside the loop, `$s` is one of the names written there. Not if they are more
# than plain names, nor if the line has another way to give `$s` a value, or to change what a
# name leads to. Then `$s` is not known, as any other variable of a loop.
RE_LOOP_VALUE = re.compile(r"(?:~(?=/|$))?[\w.%+/-]+|~")
RE_UNSTEADY = re.compile(
    r"\b(?:eval|source|ln|IFS|select|read|mapfile|readarray|declare|typeset|local|export|readonly"
    r"|unset|getopts|let)\b|\bprintf\b[^;|&\n]*\s-v|\(\(|(?<![^\s;&|({])\.\s+[^\s|;&)<>-]"
)
# A `cd` that may run more than once: in a loop or in a function.
RE_MOVES_AGAIN = re.compile(
    r"(?:\b(?:for|while|until|function)\b|\(\s*\)).*\b(?:cd|pushd|popd|chdir)\b", re.DOTALL
)

KEYWORDS = frozenset({"if", "then", "elif", "else", "while", "until", "do", "{", "!"})
GREPS = frozenset({"grep", "egrep", "fgrep", "zgrep", "ugrep"})
SEARCHERS = frozenset({"rg", "ag", "ack", "pt"})
# Their options that take a value: `-e .` is no folder. The pattern is one of them or the
# first operand.
GREP_VALUES = frozenset("efmABCdD")
SEARCH_VALUES = frozenset("efmABCgtTjMrE")
LONG_VALUES = frozenset(
    {
        "--regexp", "--file", "--max-count", "--after-context", "--before-context", "--context",
        "--include", "--exclude", "--exclude-dir", "--exclude-from", "--directories", "--devices",
        "--label", "--binary-files", "--glob", "--iglob", "--type",
        "--type-not", "--threads", "--max-columns", "--replace", "--encoding", "--max-depth",
        "--ignore-file", "--ignore", "--ignore-dir", "--sort", "--sortr",
    }
)  # fmt: skip
FINDERS = frozenset({"find", "fd", "fdfind"})
RUNS_FOUND = frozenset({"-exec", "-execdir", "-ok", "-okdir", "-x", "-X", "--exec", "--exec-batch"})
ARCHIVERS = frozenset({"zip", "7z", "7za", "7zz", "cpio", "pax"})
COPIERS = frozenset({"cp", "rsync", "scp", "mv"})
TARS = frozenset({"tar", "bsdtar", "gtar"})
# They take the toolkit, or its codex/, as an operand and print no text of a file.
HARMLESS = frozenset(
    {
        "cd", "pushd", "popd", "test", "[", "[[", "export", "declare", "typeset", "local",
        "readonly", "ls", "tree", "du", "stat", "file", "echo", "printf", "readlink", "realpath",
        "basename", "dirname",
    }
)  # fmt: skip
LISTERS = HARMLESS - {"cd", "pushd", "popd", "test", "[", "[["} | FINDERS
# What git may do in a toolkit: nothing that prints the content of a file.
GIT_SAFE = frozenset(
    {
        "status", "rev-parse", "branch", "remote", "fetch", "pull", "describe", "tag", "rev-list",
        "merge-base", "symbolic-ref", "for-each-ref", "ls-remote", "version",
    }
)  # fmt: skip
RE_LOG_OPTION = re.compile(
    r"-\d+|-n\d*|--(?:oneline|merges|no-merges|graph|all|decorate|no-decorate|first-parent"
    r"|reverse|abbrev-commit|stat|name-only|name-status|(?:max-count|format|pretty|date|since"
    r"|until|author|grep)(?:=.*)?)",
    re.DOTALL,
)


@dataclass(frozen=True)
class Reader:
    """How a command reads the folders it is given."""

    recursive: bool = False  # the files below them
    follows: bool = False  # also through the links it finds on its way


def _letters(args: Iterable[str]) -> set[str]:
    """The letters of every bundle of short options (`-rn`)."""
    return {letter for arg in args if re.match(r"-[A-Za-z]", arg) for letter in arg[1:]}


def _long(args: Iterable[str]) -> set[str]:
    return {arg.partition("=")[0] for arg in args if arg.startswith("--")}


def _search_line(name: str, args: list[str]) -> tuple[set[str], list[str]]:
    """(the letters of its short options, its folders) of a grep or a searcher."""
    values = GREP_VALUES if name in GREPS else SEARCH_VALUES
    letters: set[str] = set()
    operands: list[str] = []
    given = "--files" in args  # the pattern is not the first operand
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            operands += args[i + 1 :]
            break
        if arg.startswith("--"):
            given |= arg.partition("=")[0] in ("--regexp", "--file")
            i += arg in LONG_VALUES or (name == "rg" and arg in ("--color", "--colors"))
        elif len(arg) > 1 and arg[0] == "-":
            at = next((at for at, letter in enumerate(arg) if at and letter in values), None)
            letters |= {*arg[1:]} if at is None else {*arg[1 : at + 1]}
            i += at == len(arg) - 1  # its value is the next word
        else:
            operands.append(arg)
        i += 1
    given |= bool(letters & {"e", "f"})
    return letters, operands if given else operands[1:]


def _grep(args: list[str], short: set[str], long: set[str]) -> Reader:
    follows = "R" in short or "--dereference-recursive" in long
    by_option = bool({"recurse", "-drecurse", "--directories=recurse"} & set(args))
    return Reader(follows or by_option or "r" in short or "--recursive" in long, follows)


def _copy(args: list[str], short: set[str], long: set[str]) -> Reader:
    recursive = bool({"r", "R", "a"} & short or {"--recursive", "--archive"} & long)
    return Reader(recursive, bool({"L", "k"} & short or {"--dereference", "--copy-links"} & long))


def _tar(args: list[str], short: set[str], long: set[str]) -> Reader:
    mode = args[0].lstrip("-") if args and not args[0].startswith("--") else ""
    adds = bool({"c", "r", "u"} & {*mode, *short} or {"--create", "--append", "--update"} & long)
    return Reader(adds, "h" in {*mode, *short} or "--dereference" in long)


def reader(name: str, args: list[str]) -> Reader:
    short, long, every = _letters(args), _long(args), set(args)
    if name in GREPS:
        return _grep(args, _search_line(name, args)[0], long)
    if name in ("cp", "rsync"):
        return _copy(args, short, long)
    if name in TARS:
        return _tar(args, short, long)
    others = {
        **dict.fromkeys(SEARCHERS, Reader(True, bool({"-L", "--follow"} & every))),
        "ag": Reader(True, bool({"-f", "--follow"} & every)),  # in rg, -f is a file of patterns
        **dict.fromkeys(
            FINDERS, Reader(bool(RUNS_FOUND & every), bool({"-L", "-follow", "--follow"} & every))
        ),
        **dict.fromkeys(ARCHIVERS, Reader(True, not {"-y", "--symlinks"} & every)),
        **dict.fromkeys(
            ("diff", "colordiff"),
            Reader("r" in short or "--recursive" in long, "--no-dereference" not in long),
        ),
        "scp": Reader("r" in short, True),
        "mv": Reader(True),
        "git": Reader("--no-index" in every),
    }
    return others.get(name, Reader())


def _folders(name: str, args: list[str]) -> list[str]:
    """The operands of a reader that may be folders; `.` without any."""
    operands = _guard._operands(args)
    if name in FINDERS:
        first = next(
            (i for i, a in enumerate(args) if a[:1] in "-(!" and a not in ("-L", "-H")), None
        )
        operands = [a for a in args[:first] if a not in ("-L", "-H")]
    elif name in GREPS | SEARCHERS:
        operands = _search_line(name, args)[1]
    elif name in COPIERS:  # where it writes is for the guard of writes
        target, operands, _ = _guard._destination(args, target_flag=name != "rsync")
        operands = operands or [target] * bool(target)  # rsync lists the only path it has
    return operands or ["."]


def _pieces(word: str) -> set[str]:
    """What may be a path in a word: itself, `--file=X`, `-fX`, `if=X`, `@X`, `host:X`."""
    if "\n" in word or "\0" in word or len(word) > MAX_WORD:
        return set()
    found = {word, *word.split("=", 1)[1:], *word.split(":")}
    if re.match(r"-[A-Za-z].", word):
        found.add(word[2:])
    return {piece.lstrip("@") for piece in found} - {""}


class ReadAnalyzer(_guard.BashAnalyzer):
    """Walks a line like the guard of writes (frames, variables, nested shells) and raises
    Closed where a command reaches the checks. It judges nothing else."""

    def __init__(self, command: str, cwd: Path) -> None:
        if "CODEX_HOME=" not in command:  # else, its value is not known
            given = os.environ.get("CODEX_HOME")
            command = RE_HOME_OR.sub(lambda m: "${CODEX_HOME}" if given else m[1], command)
        super().__init__(command)
        self.frame.cwd = cwd
        if os.environ.get("CODEX_HOME"):
            self.frame.vars["CODEX_HOME"] = os.environ["CODEX_HOME"]
            self.frame.exported.add("CODEX_HOME")
        # Every directory the line may be in: a `cd` may be skipped, undone or in a subshell.
        self._places = {cwd}
        self._lost = False  # it may not be in `self.cwd`: a `cd` the guard cannot be sure of
        self._in_subshell = False
        self._fed = bool(RE_FEEDS.search(command))
        self._dots = bool(RE_DOTS.search(command))
        self._home_hinted = bool(RE_HINT_HOME.search(command))
        self._hinted = self._home_hinted or bool(RE_HINT.search(command))
        # The loops around the current command: (variable, its values if they are known).
        self._loops: list[tuple[str, tuple[str, ...]]] = []
        self._looped: dict[str, list[str]] = {}  # dynamic word -> all it may be, if known
        unquoted = RE_QUOTING.sub("", command.replace("\\\n", ""))
        self._texts = (command, unquoted)  # the line, to look for what it does to a variable
        self._steady = not any(map(RE_UNSTEADY.search, self._texts))
        self._moves_again = any(map(RE_MOVES_AGAIN.search, self._texts))

    def judge(self) -> None:
        if RE_NAMED.search(RE_QUOTING.sub("", self.raw)):
            raise Closed(self.raw)
        self.run()

    def _unfollowed(self) -> None:
        if self._hinted and CHECKS[0] in self.raw.casefold():
            raise Closed(self.raw)

    def _hidden_make(
        self, text: str, commands: list[_shell.Command], misread: bool, cut: bool
    ) -> None:
        """A rule of the guard of writes."""

    # ── loops over names written in the line ─────────────────────────────────

    def _whole(self, simple: _shell.Command, depth: int) -> None:
        loops = [*self._loops]  # its pieces are walked too
        super()._whole(simple, depth)
        self._loops = loops

    def _nested(
        self,
        body: str,
        depth: int,
        everything: bool,
        cwd: Path | None = None,
        loops: bool = True,
    ) -> None:
        """Another shell knows the loops only if it has every variable (`$(…)`)."""
        saved = self._loops, self._looped
        self._loops, self._looped = [*self._loops] if everything and loops else [], {}
        try:
            super()._nested(body, depth, everything, cwd)
        finally:
            self._loops, self._looped = saved

    def _enter_loop(self, words: list[_shell.Word]) -> None:
        """Follow `for`, `while`, `until` and `done`, which are keywords only if unquoted."""
        for i, word in enumerate(words):
            if word.raw in ("for", "select"):
                self._loops.append(self._loop(words[i + 1 :]))
            elif word.raw == "done" and self._loops:
                self._loops.pop()
            elif word.raw in ("while", "until"):
                self._loops.append(("", ()))
            if word.raw not in KEYWORDS:
                return

    def _loop(self, words: list[_shell.Word]) -> tuple[str, tuple[str, ...]]:
        """(variable, values) of `s in a b`; without values if they are not sure."""
        if len(words) < 3 or words[1].raw != "in" or not self._steady:
            return "", ()
        name = re.escape(words[0].raw)
        sets = re.compile(rf"\bfor\s+{name}\b|(?<![\w$]){name}(?:\[[^\]]*\])?\+?=")
        if any(len(sets.findall(text)) != 1 for text in self._texts):
            return "", ()
        plain = all(p.kind in (_shell.LIT, _shell.QUOTED) for w in words[2:] for p in w.parts)
        values = tuple("".join(part.text for part in word.parts) for word in words[2:])
        known = plain and all(map(RE_LOOP_VALUE.fullmatch, values))
        return words[0].raw, values if known else ()

    def _word(self, word: _shell.Word, depth: int) -> tuple[str, bool]:
        text, dynamic = super()._word(word, depth)
        if dynamic:
            self._looped[text] = self._in_loops(word)
        return text, dynamic

    def _in_loops(self, word: _shell.Word) -> list[str]:
        """All that a word with variables of the loops may be; nothing if that is not sure."""
        loops = {} if self.frame.tainted else dict(self._loops)
        found = [""]
        for part in word.parts:
            options: tuple[str, ...] = ()
            if part.kind in (_shell.LIT, _shell.QUOTED):
                options = (part.text,)
            elif part.kind == _shell.VAR and part.text:
                value = self.frame.lookup(part.text)
                options = loops.get(part.text, ()) if value is None else (value,)
            found = [head + tail for head in found for tail in options]
            if len(found) > MAX_SPELLINGS:
                return []
        relative = any(not text.startswith(("/", "~")) for text in found)
        climbs = any(".." in text and (PATTERN | {"{"}) & set(text) for text in found)
        return [] if climbs or (relative and self._moves_again) else found

    def _simple(self, simple: _shell.Command, depth: int) -> None:
        self._enter_loop(simple.words)
        frame = self.frame
        self._in_subshell = bool(simple.subshell)
        words, dynamic, prefix = self._words(simple, depth, frame)
        self._dynamic = set(dynamic)
        for word in (*simple.in_targets, *simple.out_targets):
            text, unknown = self._word(word, depth)
            self._dynamic |= {text} if unknown else set()
            if not word.is_proc:
                self._reach(text)
        if not words:  # a plain assignment: it stays in this shell
            self.frame = frame
            frame.vars.update(prefix)
        self._stdin, self._stdin_expands = simple.stdin, simple.stdin_expands
        for body, expands in zip(simple.stdin, simple.stdin_expands, strict=True):
            for inner in _shell.substitutions(body) if expands else ():
                self._nested(inner, depth, everything=True)
        try:
            for word_text in words:
                self._reach(word_text)
            self._wrapped_command(words, depth)
        finally:
            if self.frame is not frame:  # prefix assignments end with the command
                frame.cwd, frame.cwd_dynamic = self.frame.cwd, self.frame.cwd_dynamic
                self.frame = frame

    def _wrapped_command(self, words: list[str], depth: int) -> None:
        """The command after `then`, `X=y`, `env -C DIR`, `timeout 5`…"""
        while words and (words[0] in KEYWORDS or _is_assignment(words[0])):
            words = words[1:]
        rest = _guard.strip_wrappers(words)
        before = words[: len(words) - len(rest)]
        if rest and before:
            moved = _guard._env_chdir(before)
            if moved is not None:
                self._move(moved)
                for word in rest:
                    self._reach(word)
            self._command_in(moved, rest, depth)
        elif rest:
            self._command(rest, depth)

    def _command(self, words: list[str], depth: int) -> None:
        name, args = os.path.basename(words[0]), words[1:]
        if name in ("cd", "pushd"):
            args = [arg for arg in args if arg not in ("-P", "-L", "-e", "--")]
            self._move(args[0] if args else "~")
            self._cd(args, depth)
            return
        self._lost |= name == "popd"
        self._folders_of(name, args)
        self._code(name, words, depth)
        if name == "git":
            self._git(args, depth)
        elif name == "eval":
            self.run(" ".join(args), depth + 1)
        elif name == "xargs":
            self._wrapped_command(args[_guard._xargs_options(args)[0] :], depth)
        elif name in FINDERS:
            self._found(args, depth)
        elif name in _guard.DECLARERS or name in ("unset", "read", "printf", "for", "select"):
            self._variables(name, args)
        elif name in ("source", "."):
            self.frame.tainted = True

    def _found(self, args: list[str], depth: int) -> None:
        for i, arg in enumerate(args):
            if arg in RUNS_FOUND:
                self._wrapped_command(args[i + 1 :], depth)
                return

    # ── paths ────────────────────────────────────────────────────────────────

    def _move(self, target: str | None) -> None:
        unknown = target is None or target in self._dynamic or len(self._places) > MAX_PLACES
        self._lost |= unknown or self._in_subshell or not self._sure_cd
        if target is None or unknown:
            return
        for place in tuple(self._places):  # `cd ..` leaves a link by where it is written
            spelled = Path(os.path.normpath(place / os.path.expanduser(target)))
            self._places |= {spelled, *walk(real(place), target)}

    def _paths(self, word: str, here: bool = False) -> set[Path]:
        """The real paths a word may stand for, from every place the line may be in. `here`:
        only from where it is, if that is known."""
        places = {self.cwd} if here and not self._lost else {*self._places, self.cwd}
        found: set[Path] = set()
        looped = self._looped.get(word, []) if word in self._dynamic else []
        unknown = word in self._dynamic and not looped
        for piece in {piece for text in looped or [word] for piece in _pieces(text)}:
            for spelled in spellings(piece):
                if unknown:
                    found |= self._guesses(spelled)
                    continue
                for place in places:
                    found |= walk(real(place), spelled, self._dots)
        return found

    def _guesses(self, spelled: str) -> set[Path]:
        """A word with a part the guard cannot know: the rest of it, from where that part may
        have led."""
        parts = RE_QUOTING.sub("", _guard.RE_DYNAMIC_PART.sub("\0", spelled)).split("/")
        bases = {ROOT, TOOLKIT, TOOLKIT / "lib"}
        bases |= {TOOLKIT / CHECKS[0]} if RE_HINT.search(self.raw) else set()
        for home in CODEX_HOMES if self._home_hinted else ():
            bases |= {home, home.parent}
        found: set[Path] = set()
        for i, part in enumerate(parts):
            if "\0" not in part:
                continue
            rest = [p.replace("\0", "*") for p in parts[i:]]
            for tail in (rest if part != "\0" else [], rest[1:]):
                for base in bases if tail else ():
                    found |= walk(base, "/".join(tail), self._dots)
        return found

    def _reach(self, word: str) -> None:
        if any(closed(path) for path in self._paths(word)):
            raise Closed(word)

    def _folders_of(self, name: str, args: list[str]) -> None:
        """A folder above the checks, given to a command that reads what is below it."""
        reads = reader(name, args)
        listed = name in LISTERS and self._fed
        every = {path for arg in args for path in self._paths(arg)}
        if name not in HARMLESS | {"find", "git", "fd", "fdfind"} and any(map(whole, every)):
            raise Closed(f"{name} {' '.join(args)}")
        if not (reads.recursive or listed):
            return
        folders = _folders(name, args)
        for folder in self._dynamic & set(folders) if reads.recursive else ():
            looped = self._looped.get(folder, [])
            if looped and not any((PATTERN | {"{"}) & set(text) for text in looped):
                continue  # known: it is judged below, as any other
            # With the home of Codex, only if no name comes after the part that is not known.
            tail = _guard.RE_DYNAMIC_PART.split(folder)[-1].strip("/.'\"")
            if RE_HINT.search(self.raw) or (self._home_hinted and not tail):
                raise Closed(f"{name} {' '.join(args)}")
        for path in {path for folder in folders for path in self._paths(folder, here=True)}:
            if whole(path) or above(path) or (reads.follows and above_a_link(path)):
                raise Closed(f"{name} {' '.join(args)}")

    # ── code ─────────────────────────────────────────────────────────────────

    def _code(self, name: str, words: list[str], depth: int) -> None:
        """What a shell, an interpreter or a script of the project runs."""
        args = words[1:]
        if name in _guard.SHELLS:
            body = _guard._shell_body(args)
            if body is not None:
                self._nested(args[body], depth, everything=False)
            for text in self._stdin if body is None else ():
                self._nested(text, depth, everything=True, loops=False)
        elif not _guard.AWKS.match(name) and (runs := self._runs_text(name, args)) is not None:
            self._inline(name, runs[0])
        self._script_text(name, words)

    def _inline(self, name: str, code: str) -> None:
        named = all(part.search(code) for part in RE_PARTS) or RE_JOINED_HOME.search(code)
        home = RE_BARE_HOME.search(code) and RE_USER_HOME.search(code)
        every = RE_WHOLE.search(code) or RE_WHOLE_HOME.search(code) or home
        if named or every or whole(real(self.cwd)):
            raise Closed(f"the code given to {name}")
        for spelled in _paths_in(code):
            self._reach(spelled)

    def _script_text(self, name: str, words: list[str]) -> None:
        """A script of the project is judged only by whether a path in it is of the folder."""
        script: str | None = None
        if name in _guard.SHELLS or _guard.INTERPRETERS.match(name):
            script = _guard._script_operand(name, words[1:])
        elif name in ("source", "."):
            script = next(iter(words[1:]), None)
        elif "/" in words[0]:
            script = words[0]
        text = self._script(script) if script is not None else None
        joined = RE_JOINED.search(text or "") or RE_JOINED_HOME.search(text or "")
        if joined or RE_NAMED.search(RE_QUOTING.sub("", text or "")):
            raise Closed(f"the script {script}")
        for spelled in _paths_in(text or ""):
            if PATTERN & set(spelled):  # without one, RE_NAMED says it
                self._reach(spelled)

    # ── git ──────────────────────────────────────────────────────────────────

    def _git(self, args: list[str], depth: int) -> None:
        """The history of a toolkit has the texts too."""
        i, _ = self._git_globals(args)
        sub, rest = (args[i], args[i + 1 :]) if i < len(args) else ("version", [])
        places = {real(self.cwd)}
        for option, value in zip(args[:i], [*args[1:i], ""], strict=False):
            name, _, glued = option.partition("=")
            if name in _guard.GIT_WHERE_OPTS:
                places |= self._paths(glued or value)
        for variable in _guard.GIT_LOCATION_VARS:
            places |= self._paths(self.frame.vars.get(variable) or "")
        taken = {path for arg in rest for path in self._paths(arg)}
        inside = any(_of_a_toolkit(path) for path in places)
        plain = sub in GIT_SAFE or (sub == "log" and _only_subjects(rest))
        if any(map(whole, taken)) or (inside and not plain):
            raise Closed(f"git {' '.join(args)}")


def _paths_in(code: str) -> set[str]:
    return {word for word in RE_CODE_WORD.findall(code) if "/" in word}


def _is_assignment(word: str) -> bool:
    return _guard.RE_ASSIGNMENT.match(word) is not None


def _of_a_toolkit(path: Path) -> bool:
    if path.is_relative_to(ROOT):
        return False
    if any(path.is_relative_to(home) for home in CODEX_HOMES):  # not the git of one skill
        tops = (folder for folder in (path, *path.parents) if os.path.exists(folder / ".git"))
        top = next(tops, ROOT)
        return any(home.is_relative_to(top) for home in CODEX_HOMES)
    return any(is_toolkit(folder) for folder in (path, *path.parents))


def _only_subjects(args: list[str]) -> bool:
    """`git log` with no option that prints the changes."""
    return all(RE_LOG_OPTION.fullmatch(arg) for arg in args if arg.startswith("-"))


def guard_shell(payload: object) -> None:
    """Both guards on one line, in one process: importing the first one takes most of it."""
    _guard.guard_bash(payload)
    tool_input, cwd = call_of(payload)
    command = str(tool_input["command"])  # a string: guard_bash refuses the rest
    if command.strip() and ROOT != TOOLKIT:  # else, a session that develops the toolkit
        ReadAnalyzer(command, cwd).judge()


if __name__ == "__main__":
    raise SystemExit(run_hook(guard_shell, (Closed, _guard.Blocked)))
