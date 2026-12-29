"""The reset time in what Codex and Claude say when their quota is over."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from _orchestrate_quota import find_quota, parse_reset

NOW = datetime(2026, 12, 29, 15, 48).astimezone()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("You've hit your usage limit. Upgrade to Pro, or try again at 5:30 PM.", (29, 17, 30)),
        ("You've hit your usage limit. Try again at Dec 31st, 2026 9:05 AM.", (31, 9, 5)),
        ("You've hit your session limit · resets 7pm (Europe/Madrid)", (29, 19, 0)),
        ("You've hit your weekly limit · resets Dec 30 at 3:15pm", (30, 15, 15)),
        ("usage limit reached, your limit will reset at 17:45", (29, 17, 45)),
        ("You've hit your session limit · resets 1am", (30, 1, 0)),
        ("usage limit: try again in 2 hours 13 minutes", (29, 18, 1)),
        ("usage limit: resets in 40m", (29, 16, 28)),
        ("usage limit: resets 12am", (30, 0, 0)),
    ],
    ids=["codex", "codex-date", "claude", "claude-date", "24h", "tomorrow", "in", "in-min", "12am"],
)
def test_the_reset_is_read(text: str, expected: tuple[int, int, int]) -> None:
    reset = parse_reset(text, NOW)
    assert reset is not None
    assert (reset.day, reset.hour, reset.minute) == expected
    assert reset >= NOW


def test_a_date_of_january_is_of_the_next_year() -> None:
    reset = parse_reset("weekly limit · resets Jan 2 at 9am", NOW)
    assert reset is not None and (reset.year, reset.month) == (2027, 1)


@pytest.mark.parametrize(
    "text",
    ["You've hit your usage limit.", "usage limit, resets 5", "usage limit resets at 27:80",
     "usage limit resets Foo 3 at 5pm", "usage limit resets Feb 31 at 5pm"],
    ids=["none", "no-unit", "no-hour", "no-month", "no-day"],
)  # fmt: skip
def test_no_time_is_guessed(text: str) -> None:
    assert parse_reset(text, NOW) is None


def test_the_last_message_of_the_screen_counts() -> None:
    screen = (
        "You've hit your usage limit, try again at 3 PM\nwork\n  session limit · resets 6pm\n❯ "
    )
    assert find_quota(screen) == "session limit · resets 6pm"


@pytest.mark.parametrize(
    "screen",
    ["all green", "the rate limit of the API is a constant", "test_session_limit passed"],
    ids=["nothing", "code", "a-test"],
)
def test_talk_of_limits_is_no_quota(screen: str) -> None:
    assert find_quota(screen) == ""


@pytest.mark.parametrize(
    ("text", "minutes"),
    [("session limit · resets 3:47pm", 1), ("weekly limit · resets Dec 29 at 3:30pm", 18)],
    ids=["hour", "date"],
)
def test_a_reset_that_has_just_passed_is_not_tomorrows(text: str, minutes: int) -> None:
    reset = parse_reset(text, NOW)
    assert reset is not None and NOW - reset == timedelta(minutes=minutes)


def test_a_date_too_far_is_an_old_message() -> None:
    assert parse_reset("weekly limit · resets Dec 20 at 9am", NOW) is None


def test_an_hour_far_from_now_is_an_old_message() -> None:
    assert parse_reset("session limit · resets 3:10pm", NOW) is None
