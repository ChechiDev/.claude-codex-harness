"""The project's own copy of the workflow rules (issue #137).

Claude Code drops, without a word, an import whose file resolves outside the project, and
harness/ is a link to the toolkit: `@harness/WORKFLOW.md` never reached a session (unless
the external imports of that project were approved for another one). So CLAUDE.md imports
`@.harness/WORKFLOW.md`: a real file, one per clone, out of git, equal to the toolkit's.

This module knows what a CLAUDE.md imports and compares and writes the copy; what git has
to say about it, and who calls it, is in _upgrade.py.
"""

from __future__ import annotations

import os
import re
import secrets
from pathlib import Path

SOURCE = Path(__file__).resolve().parent / "WORKFLOW.md"
COPY = ".harness/WORKFLOW.md"
IMPORT = f"@{COPY}"
OLD_IMPORT = "@harness/WORKFLOW.md"
RE_FENCE = re.compile(r" {0,3}(`{3,}(?=[^`]*$)|~{3,})")
CODE = 4  # an indented code block: this many columns more than the text around it
RE_LIST_ITEM = re.compile(r"\s*([-*+]|\d{1,9}[.)])(\s|$)")
# What may stand before a fence in its line: the markers of quotes and list items.
RE_MARKERS = re.compile(r"(?: {0,3}(?:>|(?:[-*+]|\d{1,9}[.)])(?=\s)) ?)+")
# An escaped character, the backticks that may open a code span, or the start of a comment.
RE_OPENS = re.compile(r"\\.|(?P<ticks>`+)|<!--")
# A line that is not the next one of a paragraph: blank, a heading, a list item, a rule, a
# comment.
RE_NOT_TEXT = re.compile(
    r"\s*(?:$|<!--|#{1,6}(?:\s|$)|(?:[-*+]|\d{1,9}[.)])\s|=+\s*$|([-*_])(?:\s*\1){2,}\s*$)"
)
RE_QUOTE = re.compile(r"(?: {0,3}> ?)+")


def _indent(line: str) -> int:
    text = line.expandtabs(4)
    return len(text) - len(text.lstrip())


def _fence_closes(line: str, fence: str, quoted: bool) -> bool:
    text = line.strip().lstrip("> ") if quoted else line.strip()
    return len(text) >= len(fence) and set(text) == {fence[0]}


def _end_of(opened: str, line: str, at: int) -> int:
    """Where what <opened> it (a comment, or a code span: as many backticks) ends, or -1."""
    closes = "-->" if opened == "<!--" else rf"(?<!`){opened}(?!`)"
    end = re.compile(closes).search(line, at)
    return end.end() if end else -1


def _outside_spans(line: str, opened: str, rest: list[str]) -> tuple[str, str]:
    """<line> without its code spans and comments, and what opened the one that goes on
    after it, or "". rest: the lines after it in its paragraph, where a span may close."""
    kept, at = "", 0
    while True:
        if opened:
            at = _end_of(opened, line, at)
            if at < 0:
                return kept, opened
            opened = ""
        found = RE_OPENS.search(line, at)
        if found is None:
            return kept + line[at:], ""
        kept, at = kept + line[at : found.start()], found.end()
        ticks = found["ticks"]
        closed = ticks and any(_end_of(ticks, text, 0) >= 0 for text in [line[at:], *rest])
        if closed or found.group() == "<!--":
            kept, opened = kept + " ", found.group()
        else:  # these characters are text
            kept += found.group()


def _rest_of_paragraph(line: str, after: list[str]) -> list[str]:
    """The lines <after> <line> that go on with its paragraph."""
    quote = RE_QUOTE.match(line)
    own = line[quote.end() :] if quote else line
    if RE_NOT_TEXT.match(own) and not RE_LIST_ITEM.match(own):
        return []
    rest: list[str] = []
    for text in after:
        marks = RE_QUOTE.match(text)
        inner = text[marks.end() :] if marks else text
        if (marks and not quote) or RE_NOT_TEXT.match(inner) or RE_FENCE.match(inner.lstrip()):
            break
        rest.append(inner)
    return rest


class _Reader:
    """Reads a CLAUDE.md line by line as Claude Code looks for imports in it."""

    def __init__(self) -> None:
        self.fence = ""  # what opened the fenced block that goes on
        self.quoted = False  # that block is in a quote, and ends with it
        self.opened = ""  # what opened the comment or the code span that goes on
        self.in_text = False  # the line before is text: an indented one goes on with it
        self.margin = 0  # the column of the text of the list item it is in; 0 in none

    def read(self, line: str, after: list[str]) -> str:
        """<line> without what is code or a comment; "" when it all is. after: the lines
        that follow it."""
        if self.fence and self.quoted and not line.lstrip().startswith(">"):
            self.fence = ""
        if self.fence:
            code = not self.quoted and _indent(line) >= self.margin + CODE
            if not code and _fence_closes(line, self.fence, self.quoted):
                self.fence = ""
            return ""
        if not self.opened:
            if not line.strip():
                self.in_text = False
                return ""
            if _indent(line) >= self.margin + CODE and not self.in_text:
                return ""
            item = RE_LIST_ITEM.match(line)
            if item:
                self.margin = len(item.group().expandtabs(4))
            elif not self.in_text and not line[0].isspace():
                self.margin = 0
            if self._opens_fence(line):
                return ""
        rest = _rest_of_paragraph(line, after) if "`" in line else []
        kept, self.opened = _outside_spans(line, self.opened, rest)
        self.in_text = bool(line.strip())
        return kept

    def _opens_fence(self, line: str) -> bool:
        markers = RE_MARKERS.match(line)
        inner = line[markers.end() :] if markers else line
        opens = RE_FENCE.match(inner.lstrip() if self.margin else inner)
        if opens is None:
            return False
        self.fence, self.in_text = opens.group(1), False
        self.quoted = markers is not None and ">" in markers.group()
        return True


def _read_lines(text: str) -> list[str]:
    reader, lines = _Reader(), text.splitlines()
    return [reader.read(line, lines[n:]) for n, line in enumerate(lines, start=1)]


def imports(text: str, line: str) -> bool:
    """Whether a CLAUDE.md with <text> has the import <line>."""
    wanted = re.compile(rf"(?:^|\s){re.escape(line)}(?=\s|$)")
    return any(wanted.search(read) for read in _read_lines(text))


def upgraded(text: str) -> str:
    """<text> with the old import, where it is alone in its line as the template writes it,
    replaced by the new one. Never dropped, even with the new one elsewhere: that one may be
    code that this module misreads, and Claude Code loads a file imported twice only once."""
    lines = zip(text.splitlines(keepends=True), _read_lines(text), strict=True)
    return "".join(
        raw.replace(OLD_IMPORT, IMPORT) if raw.rstrip() == read.strip() == OLD_IMPORT else raw
        for raw, read in lines
    )


def import_problem(text: str) -> str:
    """Why the rules may not reach a session of a project with this CLAUDE.md, or ""."""
    if imports(text, OLD_IMPORT):
        return (
            f"CLAUDE.md imports {OLD_IMPORT}, which goes through the harness/ link: Claude Code "
            "does not load it unless this project's external imports were approved"
        )
    if not imports(text, IMPORT):
        return f"CLAUDE.md does not import {IMPORT}: a session starts without the harness rules"
    return ""


def in_sync(root: Path) -> bool:
    """The copy is a regular file (a link would not load) with the toolkit's text."""
    copy = root / COPY
    try:
        return not copy.is_symlink() and copy.is_file() and copy.read_bytes() == SOURCE.read_bytes()
    except OSError:  # unreadable: write() replaces it, or says why it cannot
        return False


def write(root: Path) -> None:
    """Make or replace the copy, whole or not at all; a link there is replaced, never
    followed. Raises OSError."""
    copy = root / COPY
    copy.parent.mkdir(exist_ok=True)
    tmp = copy.with_name(f".{copy.name}.tmp-{os.getpid()}-{secrets.token_hex(4)}")
    try:
        tmp.write_bytes(SOURCE.read_bytes())
        os.replace(tmp, copy)
    finally:
        tmp.unlink(missing_ok=True)
