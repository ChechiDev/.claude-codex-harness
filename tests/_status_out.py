"""Reading `make status` output in tests: the NEXT STEP block."""

from __future__ import annotations

TITLE = "NEXT STEP"
INDENT = "  "


def next_lines(out: str) -> list[str]:
    """The lines of the NEXT STEP block under its title, as printed: exactly one block,
    its step indented two spaces, then a blank line or the end of the output; never
    the old `Next:` line."""
    lines = out.splitlines()
    assert lines.count(TITLE) == 1, out
    assert not any(line.startswith("Next:") for line in lines), out
    start = lines.index(TITLE) + 1
    end = start
    while end < len(lines) and lines[end].startswith(INDENT):
        text = lines[end].removeprefix(INDENT)
        assert text and not text[0].isspace(), out  # exactly two spaces, then the step
        end += 1
    assert end > start, out
    assert end == len(lines) or lines[end] == "", out
    return lines[start:end]


def next_step(out: str) -> str:
    """The next step of `make status`: the NEXT STEP block, its wrapped lines joined."""
    return " ".join(line.strip() for line in next_lines(out))
