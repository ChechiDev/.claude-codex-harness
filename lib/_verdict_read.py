"""Reads a review file exactly as it is on disk: its bytes, and the verdict in them.

For the gates (_verdict.py) and for who only reads what they left (_checks.py,
_parallel_publish.py). It never writes, and it is not in _harness.py so that the sandbox
contract (tests/test_i3c_sandbox.py) keeps watching that shared module for a writer.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from _harness import RE_VERDICT


def read_regular(path: Path) -> bytes | None:
    """The bytes of a regular, non-symlink file; None for anything else or nothing."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as handle:
        return handle.read()


def verdict_token(data: bytes) -> str:
    match = RE_VERDICT.search(data.decode("utf-8", errors="replace"))
    return match.group(1) if match else ""


def has_two_verdicts(data: bytes) -> bool:
    """The first one depends on the line endings: read_verdict normalises them."""
    return verdict_token(data) not in ("", verdict_token(b"\n".join(data.splitlines())))
