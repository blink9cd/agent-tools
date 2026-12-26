"""One usage read as label and value rows, shared by ``--mode status`` and ``status.html``.

Pure functions: each caller passes its own way of writing a moment (local time in the
terminal, UTC on the page).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from slow_rule import is_read_overdue
from usage_record import (
    KIND_FIVE_HOUR,
    LABEL_FIVE_HOUR,
    STATUS_FAILED,
    STATUS_SIGNED_OUT,
    STATUS_TIMED_OUT,
    UsageLimit,
    UsageRecord,
)

_PERCENT_SCALE = 100


def _limit_text(
    limit: UsageLimit, now: datetime, show_moment: Callable[[datetime], str]
) -> str:
    """What is left of *limit*, and when it resets unless that is unknown or past."""
    left = f"{round(limit.remaining * _PERCENT_SCALE)}% left"
    if limit.resets_at is None or limit.resets_at <= now:
        return left
    return f"{left} (resets {show_moment(limit.resets_at)})"


def _slow_text(
    usage: UsageRecord, now: datetime, show_moment: Callable[[datetime], str]
) -> str:
    """What stands in for numbers no read has found yet, dated once it is overdue."""
    if not is_read_overdue(usage, now):
        return "slow to answer"
    since = usage.read_at or usage.slow_since
    return f"slow to answer since {show_moment(since) if since else 'unknown'}"


def usage_rows(
    usage: UsageRecord | None,
    *,
    now: datetime,
    show_moment: Callable[[datetime], str],
) -> list[tuple[str, str]]:
    """The (label, value) rows for one target's last usage read.

    A signed-out read shows none of the old numbers, since they may be another account's.
    A failed one keeps them and dates them. So does a slow one, which says it was slow
    only once `slow_rule` finds it overdue.
    """
    if usage is None:
        return [("usage", "waiting for first reading")]
    if usage.status == STATUS_SIGNED_OUT:
        return [("usage", "signed out")]
    slow = usage.status == STATUS_TIMED_OUT
    if not usage.limits:
        text = _slow_text(usage, now, show_moment) if slow else "couldn't read usage"
        return [("usage", text)]
    rows = [
        (limit.label, _limit_text(limit, now, show_moment)) for limit in usage.limits
    ]
    # Some plans report no 5-hour limit. Saying so keeps its absence from reading as a bug.
    if all(limit.kind != KIND_FIVE_HOUR for limit in usage.limits):
        rows.insert(0, (LABEL_FIVE_HOUR, "not reported"))
    if usage.status in (STATUS_FAILED, STATUS_TIMED_OUT):
        read_at = "unknown" if usage.read_at is None else show_moment(usage.read_at)
        note = "" if slow else " (the newest read failed)"
        if slow and is_read_overdue(usage, now):
            note = " (slow to answer)"
        rows.append(("last read", f"{read_at}{note}"))
    return rows
