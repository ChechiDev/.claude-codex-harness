"""When a quota that is over comes back, read from what Codex and Claude say.

Codex: `You've hit your usage limit. … try again at 5:30 PM.` (with a date on another day).
Claude: `You've hit your session limit · resets 7pm (Europe/Madrid)`.
Both give the local time. A text without a clear time gives none: it is never guessed.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Final

from _orchestrate_base import Clock

__all__ = ["find_quota", "parse_reset", "pause"]

JUST: Final = timedelta(minutes=30)  # a reset that passed so lately is that one, not the next
FARTHEST: Final = timedelta(days=8)  # no quota lasts more: it is an old message
FARTHEST_HOUR: Final = timedelta(hours=12)  # nor an hour without its day so far away
MARGIN: Final = timedelta(minutes=2)  # after the reset, for the clocks that differ
NAP: Final = timedelta(minutes=10)  # a machine that slept wakes up into the right time

LIMIT: Final = r"\b(?:usage|session|weekly|\d+-hour|Opus|Sonnet)[ -]limits?\b"
RE_QUOTA: Final = re.compile(
    rf"(?:hit your .*{LIMIT})|(?:{LIMIT}.*\b(?:reached|resets?|try again)\b)", re.IGNORECASE
)
RE_IN: Final = re.compile(
    r"\bin\s+(?:(?P<d>\d+)\s*d(?:ays?)?\s*)?(?:(?P<h>\d+)\s*h(?:ours?)?\s*)?"
    r"(?:(?P<m>\d+)\s*m(?:in(?:utes?)?)?\b)?",
    re.IGNORECASE,
)
RE_AT: Final = re.compile(
    r"\b(?:resets?|try again)\b(?:\s+at)?\s+"
    r"(?:(?P<month>[A-Z][a-z]{2})[a-z]*\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?,?\s+"
    r"(?:(?P<year>\d{4}),?\s+)?(?:at\s+)?)?"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<half>[ap]m)?\b",
    re.IGNORECASE,
)
MONTHS: Final = ("jan", "feb", "mar", "apr", "may", "jun",
                 "jul", "aug", "sep", "oct", "nov", "dec")  # fmt: skip
HALF_DAY: Final = 12


def find_quota(screen: str) -> str:
    """The last line that says a quota is over.

    Args:
        screen: what a pane or a log shows.
    Returns:
        The line, "" when there is none.
    """
    lines = (line.strip() for line in reversed(screen.splitlines()))
    return next((line for line in lines if RE_QUOTA.search(line)), "")


def _hour(found: re.Match[str]) -> int | None:
    """The hour of the day; None without minutes nor am/pm, which could be anything."""
    hour, half = int(found["hour"]), (found["half"] or "").lower()
    if not half:
        return hour if found["minute"] else None
    if not 1 <= hour <= HALF_DAY:
        return None
    return hour % HALF_DAY + (HALF_DAY if half == "pm" else 0)


def _at(found: re.Match[str], now: datetime) -> datetime | None:
    hour = _hour(found)
    if hour is None:
        return None
    name = (found["month"] or "").lower()
    if name and name not in MONTHS:
        return None
    month, day = (MONTHS.index(name) + 1, int(found["day"])) if name else (now.month, now.day)
    year, minute = int(found["year"] or now.year), int(found["minute"] or 0)
    try:
        when = datetime(year, month, day, hour, minute, tzinfo=now.tzinfo)
        if when < now - JUST and not found["year"]:
            when = when.replace(year=year + 1) if name else when + timedelta(days=1)
    except ValueError:  # 27:80, or the 31st of February
        return None
    return when if when - now <= (FARTHEST if name else FARTHEST_HOUR) else None


def parse_reset(text: str, now: datetime) -> datetime | None:
    """When the quota comes back.

    Args:
        text: the message.
        now: when it was read.
    Returns:
        The time, or None when the text does not say it clearly.
    """
    wait = RE_IN.search(text)
    if wait and any(wait.groupdict().values()):
        days, hours, minutes = (int(wait[key] or 0) for key in ("d", "h", "m"))
        return now + timedelta(days=days, hours=hours, minutes=minutes)
    found = RE_AT.search(text)
    return _at(found, now) if found else None


def pause(text: str, clock: Clock) -> bool:
    """Wait until the quota is back.

    Args:
        text: the message that says when.
        clock: the time.
    Returns:
        False, at once, when the message does not say when.
    """
    reset = parse_reset(text, clock.now())
    if reset is None:
        return False
    while (left := reset + MARGIN - clock.now()) > timedelta(0):
        clock.sleep(min(left, NAP).total_seconds())
    return True
