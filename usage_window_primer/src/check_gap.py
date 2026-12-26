"""Tell a gap in checking, such as a night asleep, apart from a slow answer.

`slow_rule` gives a slow answer one hour. Hours in which nothing asked are not slowness, so
after a gap the count starts one check interval before the first late check. The moments
themselves are never changed: `slow_since` and `read_at` go on giving the true age.

A gap is known from what the state already holds, the last ping attempt and the last usage
read, against the moment checking could go on: a tick's own time, or, for a reader that runs
before any tick has, the moment the machine woke. A schedule that has stopped while the
machine is awake has neither, so nothing here quiets it: its hour runs on.

The menu-bar tray applies the same rule to the same moments (`CheckGap.swift`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Final

from state_store import TARGET_IDS, PrimerState, TargetState
from usage_record import UsageRecord
from usage_tick import CLAUDE_READ_INTERVAL

# How far past its interval a check may start and still be the next one. A check is dated by
# its tick's start, and the tick after it waits for that one to end, about 19 minutes at
# worst. Counting such a wait as a gap would restart the hour on every tick of the very
# machine that is slowest.
LATE_SLACK: Final = timedelta(minutes=30)


def _count_start(
    last_check: datetime, resumed: datetime, interval: timedelta
) -> datetime | None:
    """Where the hour starts when checking went on at *resumed*, or None without a gap."""
    if resumed - last_check <= interval + LATE_SLACK:
        return None
    return resumed - interval


def _ping_after_gap(
    state: TargetState, resumed: datetime, poll: timedelta
) -> TargetState:
    """*state* with its slow pings counted from after a gap that ended at *resumed*."""
    if state.slow_since is None or state.last_attempt_at is None:
        return state
    start = _count_start(state.last_attempt_at, resumed, poll)
    return state if start is None else replace(state, slow_counted_from=start)


def _usage_after_gap(
    usage: UsageRecord | None, resumed: datetime, interval: timedelta
) -> UsageRecord | None:
    """*usage* with a slow read counted from after a gap that ended at *resumed*."""
    if usage is None:
        return None
    start = _count_start(usage.checked_at, resumed, interval)
    return usage if start is None else replace(usage, slow_counted_from=start)


def count_after_gap(
    state: PrimerState,
    resumed: datetime | None,
    poll_minutes: int,
    selected: Sequence[str] = TARGET_IDS,
) -> PrimerState:
    """*state* with the hour of each *selected* target counted from after any gap.

    *resumed* is when checking went on or could have; None when that is not known, which
    leaves *state* as it is.
    """
    if resumed is None:
        return state
    poll = timedelta(minutes=poll_minutes)
    targets = dict(state.targets)
    for tid in selected:
        read_interval = max(poll, CLAUDE_READ_INTERVAL) if tid == "claude" else poll
        target = _ping_after_gap(targets[tid], resumed, poll)
        usage = _usage_after_gap(target.usage, resumed, read_interval)
        targets[tid] = replace(target, usage=usage)
    return PrimerState(targets=targets)
