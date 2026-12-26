"""The usage_window_primer tick's decisions, as pure functions of time and recorded facts.

Nothing here reads a clock, a file or a process: the caller passes ``now`` in, which is
what lets every boundary, such as a tick landing exactly on the window end, be tested
exactly.
A 5-hour window opens on the first message after the previous one ended, so a tick pings
as soon as the recorded end has passed and otherwise does nothing.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from ping_output import (
    OUTCOME_FAILED,
    OUTCOME_OK,
    OUTCOME_SIGNED_OUT,
    OUTCOME_TIMED_OUT,
    PingOutcome,
)
from state_store import TargetState
from store_fields import MAX_UTC_TIMESTAMP, MIN_UTC_TIMESTAMP

WINDOW_LENGTH = timedelta(hours=5)
# How far past a full window from the ping a reported end is still believed. A window
# that opens with the ping ends WINDOW_LENGTH later by the server's clock, and this
# machine's clock may run behind the server's. Fifteen minutes covers an unsynchronized
# clock's ordinary drift while staying far short of a second window.
WINDOW_END_SLACK = timedelta(minutes=15)

_SECONDS_PER_MINUTE = 60
_MINUTES_PER_HOUR = 60

SOURCE_SERVER = "server"
SOURCE_ESTIMATED = "estimated"
SOURCE_MANUAL = "manual"
OUTCOME_WEEKLY_GUARDED = "weekly_guarded"

# The recorded outcomes a timeout may replace. Any other says something is wrong or on
# hold, and a slow answer is no news about that, so it stays until the CLI answers.
_REPLACED_BY_A_TIMEOUT = (None, OUTCOME_OK, OUTCOME_TIMED_OUT)


class TickAction(StrEnum):
    """What one tick should do."""

    WAIT_FOR_START = "wait-for-start"
    PING = "ping"
    WAIT_FOR_WINDOW_END = "wait-for-window-end"


def decide_tick(
    now: datetime, start: datetime | None, window_ends_at: datetime | None
) -> TickAction:
    """Whether a tick at *now* should ping."""
    if start is not None and now < start:
        return TickAction.WAIT_FOR_START
    if window_ends_at is None or now >= window_ends_at:
        return TickAction.PING
    return TickAction.WAIT_FOR_WINDOW_END


def is_weekly_guarded(weekly_remaining: float | None, weekly_floor: float) -> bool:
    """Whether a target's weekly remaining quota is at or below *weekly_floor*."""
    return weekly_remaining is not None and weekly_remaining <= weekly_floor


def apply_weekly_guard(
    state: TargetState,
    *,
    checked_at: datetime,
    five_hour_remaining: float | None,
    weekly_remaining: float,
    weekly_resets_at: datetime | None,
) -> TargetState:
    """Record a weekly-guard skip: a good answer, so it ends any run of failures."""
    return replace(
        state,
        window_ends_at=None,
        window_end_source=None,
        last_attempt_at=checked_at,
        last_outcome=OUTCOME_WEEKLY_GUARDED,
        consecutive_failures=0,
        signed_out_since=None,
        five_hour_remaining=five_hour_remaining,
        weekly_remaining=weekly_remaining,
        weekly_resets_at=weekly_resets_at,
        slow_since=None,
    )


def end_pause(state: TargetState) -> TargetState:
    """*state* once a check has found its sign-out or its weekly pause over.

    That check is the newer answer, so whatever is slow after it is a new run: neither the
    pause nor the tries counted during it may outlast the check. Any other state is
    returned as it is.
    """
    if state.last_outcome not in (OUTCOME_WEEKLY_GUARDED, OUTCOME_SIGNED_OUT):
        return state
    return replace(
        state,
        last_outcome=OUTCOME_OK,
        signed_out_since=None,
        consecutive_failures=0,
        slow_since=None,
    )


def apply_resumed_ping(
    state: TargetState, outcome: PingOutcome, pinged_at: datetime
) -> TargetState:
    """The state after a ping sent once a check had found nothing holding pings back.

    A ping that says "signed out" outranks the check that said otherwise, so the pause
    goes on from when it began.
    """
    resumed = state if outcome.kind == OUTCOME_SIGNED_OUT else end_pause(state)
    return apply_outcome(resumed, outcome, pinged_at)


def settle_open_window(state: TargetState) -> TargetState:
    """The state after a tick found the window already open, so no ping was due.

    That ends any run of failed or slow pings: no later ping would, until the window ends
    hours from now. A sign-out is left alone, since no ping has shown that it is over.
    """
    ended = state.last_outcome in (OUTCOME_FAILED, OUTCOME_TIMED_OUT)
    return replace(
        state,
        last_outcome=OUTCOME_OK if ended else state.last_outcome,
        consecutive_failures=0,
        slow_since=None,
    )


def duration_text(delta: timedelta) -> str:
    """*delta* in whole hours and minutes, each shown only when present: ``5 h 15 min``."""
    total_minutes = int(delta.total_seconds()) // _SECONDS_PER_MINUTE
    hours, minutes = divmod(total_minutes, _MINUTES_PER_HOUR)
    parts = [f"{hours} h"] if hours else []
    if minutes or not parts:
        parts.append(f"{minutes} min")
    return " ".join(parts)


# fuzz-target
def trusted_window_end(outcome: PingOutcome, pinged_at: datetime) -> PingOutcome:
    """*outcome*, minus a reported window end no real window could have, saying why.

    A window running at *pinged_at* ends after it and at most `WINDOW_LENGTH` later, give
    or take `WINDOW_END_SLACK`. An end outside ``(pinged_at, pinged_at + WINDOW_LENGTH +
    WINDOW_END_SLACK]`` is dropped, so `apply_outcome` records the estimate instead: an
    end in the past would have every tick ping again, and one far ahead would stop the
    pings until then (a reported year-9999 end once froze the tool). The detail names
    the end that was refused, so the log shows why the source reads ``estimated``.
    """
    reported = outcome.resets_at
    latest = pinged_at + WINDOW_LENGTH + WINDOW_END_SLACK
    if reported is None or pinged_at < reported <= latest:
        return outcome
    bound = (
        f"(ping time, ping time + {duration_text(WINDOW_LENGTH)} + "
        f"{duration_text(WINDOW_END_SLACK)}]"
    )
    detail = (
        f"{outcome.detail}; server window end {reported.isoformat()} is outside "
        f"{bound}, estimated instead"
    )
    return replace(outcome, resets_at=None, detail=detail)


def _apply_timeout(state: TargetState, pinged_at: datetime) -> TargetState:
    """The state after a ping or its check timed out: the last answer, and one more try.

    Kept that way, one slow tick cannot hide a run of real failures or a pause.
    """
    replaced = state.last_outcome in _REPLACED_BY_A_TIMEOUT
    return replace(
        state,
        last_outcome=OUTCOME_TIMED_OUT if replaced else state.last_outcome,
        consecutive_failures=state.consecutive_failures + 1,
        last_attempt_at=pinged_at,
        slow_since=state.slow_since or pinged_at,
        # One left by an earlier run says nothing about a run that starts now.
        slow_counted_from=state.slow_counted_from if state.slow_since else None,
    )


def apply_outcome(
    state: TargetState, outcome: PingOutcome, pinged_at: datetime
) -> TargetState:
    """The state after a ping sent at *pinged_at* produced *outcome*.

    Every outcome records *pinged_at* as the last attempt; only one that did not fail
    records it as the last successful ping too.
    """
    if outcome.kind == OUTCOME_SIGNED_OUT:
        # The window end and last successful ping stay untouched; consecutive_failures
        # resets to 0 so the failure-streak alert does not double-fire alongside the
        # signed-out pause alert.
        return replace(
            state,
            last_outcome=outcome.kind,
            consecutive_failures=0,
            last_attempt_at=pinged_at,
            signed_out_since=state.signed_out_since or pinged_at,
            slow_since=None,
        )
    if outcome.kind == OUTCOME_TIMED_OUT:
        return _apply_timeout(state, pinged_at)
    if outcome.kind == OUTCOME_FAILED:
        # The window end is left alone, so the very next tick retries the ping.
        return replace(
            state,
            last_outcome=outcome.kind,
            consecutive_failures=state.consecutive_failures + 1,
            last_attempt_at=pinged_at,
            signed_out_since=None,
            slow_since=None,
        )
    if outcome.resets_at is not None:
        ends_at, source = outcome.resets_at, SOURCE_SERVER
    else:
        ends_at, source = pinged_at + WINDOW_LENGTH, SOURCE_ESTIMATED
    return TargetState(
        window_ends_at=ends_at,
        window_end_source=source,
        last_ping_at=pinged_at,
        last_attempt_at=pinged_at,
        last_outcome=outcome.kind,
        consecutive_failures=0,
        signed_out_since=None,
        usage=state.usage,
    )


def with_failing_since(
    before: TargetState, after: TargetState, now: datetime
) -> TargetState:
    """*after*, with when its run of failed pings began, given the state *before* the tick.

    A timeout over a failure keeps the failure, and so its run. Any other answer ends it.
    """
    if after.last_outcome != OUTCOME_FAILED:
        return replace(after, failing_since=None)
    goes_on = before.last_outcome == OUTCOME_FAILED
    return replace(
        after, failing_since=(before.failing_since if goes_on else None) or now
    )


def record_manual_last_run(state: TargetState, last_run: datetime) -> TargetState:
    """The state after the operator reports a ping at *last_run* via ``--last-run``.

    The last attempt is left alone: this tool did not send that ping.
    """
    return replace(
        state,
        window_ends_at=last_run + WINDOW_LENGTH,
        window_end_source=SOURCE_MANUAL,
        last_ping_at=last_run,
    )


def next_ping_due(
    start: datetime | None, window_ends_at: datetime | None
) -> datetime | None:
    """The earliest moment a tick would ping.

    None when nothing is recorded; a moment at or before now also means the next tick
    pings.
    """
    candidates = [moment for moment in (start, window_ends_at) if moment is not None]
    if not candidates:
        return None
    return max(candidates)


def parse_user_datetime(text: str) -> datetime:
    """An operator-typed ISO 8601 moment as UTC; one without an offset is local time.

    Raises ValueError when *text* is not ISO 8601 or lies outside the supported range.
    """
    # astimezone() on a naive datetime reads it as system local time, applying the DST
    # rule in force on that date, which an offset captured "now" would get wrong.
    try:
        utc = datetime.fromisoformat(text).astimezone(UTC)
    except OverflowError as exc:
        raise ValueError(f"{text!r} is outside the supported date range") from exc
    if utc < MIN_UTC_TIMESTAMP or utc > MAX_UTC_TIMESTAMP:
        raise ValueError(f"{text!r} is outside the supported date range")
    return utc
