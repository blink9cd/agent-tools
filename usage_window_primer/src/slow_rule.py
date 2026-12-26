"""When a slow answer stops being ordinary: the one rule every reader here follows.

A command killed at its limit says the machine was busy, not that anything broke. So a
timeout keeps the last answer. Over a good or paused one it stays quiet for `OVERDUE_AFTER`,
and only then asks for a look; over a failure or a sign-out, that trouble keeps showing.
The menu-bar tray applies the same rules to the same recorded moments.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Final

from failure_alert import is_failing
from ping_output import (
    OUTCOME_FAILED,
    OUTCOME_LIMITED,
    OUTCOME_OK,
    OUTCOME_SIGNED_OUT,
    OUTCOME_TIMED_OUT,
)
from state_store import TargetState
from usage_record import UsageRecord
from window_rules import OUTCOME_WEEKLY_GUARDED

OVERDUE_AFTER: Final = timedelta(hours=1)
# A recorded moment may lead the clock by its ordinary drift. One further ahead means the
# clock was moved back, and waiting for the clock to catch up could hide trouble for days.
FUTURE_SLACK: Final = timedelta(minutes=5)
# The answers a slow run may stay quiet over: nothing was wrong when it began.
_QUIET_ANSWERS: Final = frozenset(
    {None, OUTCOME_OK, OUTCOME_LIMITED, OUTCOME_WEEKLY_GUARDED, OUTCOME_TIMED_OUT}
)


def is_overdue(
    since: datetime | None, now: datetime, counted_from: datetime | None = None
) -> bool:
    """Whether an answer missing since *since* is due a look.

    The hour runs from *counted_from* when that is later: nothing asked before it, as while
    the machine slept (`check_gap`). An unknown start is due a look, and so is one more
    than `FUTURE_SLACK` ahead of *now*.
    """
    if since is None:
        return True
    start = max(since, counted_from or since)
    return now - start >= OVERDUE_AFTER or start - now > FUTURE_SLACK


def is_read_overdue(usage: UsageRecord, now: datetime) -> bool:
    """Whether a slow usage read is due a look.

    Counted from the last good read, whose numbers are the ones shown, or from the first
    slow one when there was never a good one.
    """
    since = usage.read_at or usage.slow_since
    return is_overdue(since, now, usage.slow_counted_from)


def _is_slow(state: TargetState) -> bool:
    """Whether the last ping timed out, with nothing wrong in the answer before it."""
    slow = state.slow_since is not None or state.last_outcome == OUTCOME_TIMED_OUT
    return slow and state.last_outcome in _QUIET_ANSWERS


def is_streak(state: TargetState) -> bool:
    """Whether so many pings in a row have not got through that *state* reads as failing.

    A weekly pause sends no pings, so failures counted before it say nothing now; only
    slow reads since the pause began can make a streak of it.
    """
    paused = state.last_outcome == OUTCOME_WEEKLY_GUARDED and state.slow_since is None
    return is_failing(state.consecutive_failures) and not paused


def is_quietly_slow(state: TargetState, now: datetime) -> bool:
    """Whether the last ping only timed out, too recently and too few times to report."""
    return (
        _is_slow(state)
        and not is_streak(state)
        and not is_overdue(state.slow_since, now, state.slow_counted_from)
    )


def is_slow_overdue(state: TargetState, now: datetime) -> bool:
    """Whether the last ping only timed out, for long or often enough to report."""
    return _is_slow(state) and not is_quietly_slow(state, now)


def has_ping_trouble(state: TargetState, now: datetime) -> bool:
    """Whether *state*'s pings are failing or signed out, a quiet timeout apart."""
    troubled = (
        state.consecutive_failures > 0 or state.last_outcome == OUTCOME_SIGNED_OUT
    )
    return troubled and not is_quietly_slow(state, now)


def _is_check_failed(state: TargetState) -> bool:
    """Whether the last sign-in check of a signed-out target ended in an error.

    An answered check leaves no tries counted, and a slow one sets ``slow_since``, so a
    count without it can only be an error's (`tick_probe`).
    """
    return (
        state.last_outcome == OUTCOME_SIGNED_OUT
        and state.consecutive_failures > 0
        and state.slow_since is None
    )


def is_tick_failed(state: TargetState, now: datetime) -> bool:
    """Whether the ping or check that left *state* makes its tick exit as failed."""
    return (
        state.last_outcome == OUTCOME_FAILED
        or _is_check_failed(state)
        or is_slow_overdue(state, now)
    )
