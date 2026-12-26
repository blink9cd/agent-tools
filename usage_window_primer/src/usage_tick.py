"""The usage reads one tick makes, kept apart from its pings.

A tick reads usage for every target whose ``show_usage`` is on, whether or not that target
is pinged. A read only ever produces a `UsageRecord`: it cannot change a ping field, cause
a ping, raise an alert, or fail the tick. So a target that cannot be read, for want of a
usable CLI included, is recorded as a failed read and the rest of the tick goes on.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final

from agy_output import AGY_3P_TARGET, AgyBucketQuota, AgyUsageSnapshot
from claude_usage import read_claude_usage
from install_checks import batch_shim_problem
from process_run import Runner
from state_store import PrimerConfig, TargetConfig
from usage_record import (
    KIND_FIVE_HOUR,
    KIND_WEEKLY,
    LABEL_FIVE_HOUR,
    LABEL_WEEKLY,
    STATUS_FAILED,
    STATUS_OK,
    STATUS_SIGNED_OUT,
    STATUS_TIMED_OUT,
    UsageLimit,
    UsageRecord,
    failed_read,
    successful_read,
)

# A Claude read starts a whole CLI process, so it runs less often than the ticks do.
CLAUDE_READ_INTERVAL: Final = timedelta(minutes=15)
# The scheduler fires a few seconds either side of its slot; without this allowance a tick
# a second early would push the read out by a whole further poll.
TICK_JITTER: Final = timedelta(minutes=1)


def _usable_cli(tcfg: TargetConfig, platform: str) -> str | None:
    """*tcfg*'s recorded CLI, or None when there is none a read may run."""
    path = tcfg.binary_path
    if path is None or batch_shim_problem(path, platform) is not None:
        return None
    return path


def shared_agy_cli(
    config: PrimerConfig,
    pinged: Sequence[str],
    shown: Sequence[str],
    *,
    platform: str,
) -> str | None:
    """The ``agy`` one shared read runs for the *pinged* and *shown* Antigravity targets.

    A pinged target's comes first: the tick has already refused to start without it.
    """
    for target_id in (*pinged, *shown):
        path = _usable_cli(config.targets[target_id], platform)
        if path is not None:
            return path
    return None


def _bucket_limits(bucket: AgyBucketQuota) -> tuple[UsageLimit, ...]:
    """The limits *bucket* reports a remaining fraction for."""
    rows = (
        (
            KIND_FIVE_HOUR,
            LABEL_FIVE_HOUR,
            bucket.five_hour_remaining,
            bucket.five_hour_resets_at,
        ),
        (KIND_WEEKLY, LABEL_WEEKLY, bucket.weekly_remaining, bucket.weekly_resets_at),
    )
    return tuple(
        UsageLimit(kind, label, remaining, resets_at)
        for kind, label, remaining, resets_at in rows
        if remaining is not None
    )


def usage_from_snapshot(
    target_id: str,
    before: UsageRecord | None,
    snapshot: AgyUsageSnapshot | None,
    now: datetime,
) -> UsageRecord:
    """*target_id*'s record after the shared read gave *snapshot* (None: it never ran)."""
    if snapshot is None:
        return failed_read(before, STATUS_FAILED, now=now)
    if snapshot.outcome != STATUS_OK:
        # The snapshot names its other outcomes as a usage status does.
        return failed_read(before, snapshot.outcome, now=now)
    bucket = snapshot.buckets.get(target_id)
    limits = _bucket_limits(bucket) if bucket is not None else ()
    if not limits:
        return failed_read(before, STATUS_FAILED, now=now)
    name = snapshot.third_party_name if target_id == AGY_3P_TARGET else None
    return successful_read(limits, now=now, display_name=name)


def is_claude_read_due(
    before: UsageRecord | None, now: datetime, *, force_on_error: bool = False
) -> bool:
    """Whether the last attempt is old enough, or lies in the future (a reset clock).

    A signed-out one is always due, so signing back in shows on the next tick. When
    *force_on_error* is True (manual Ping Now), failed or timed-out reads bypass the
    15-minute throttle as well.
    """
    if before is None or before.status == STATUS_SIGNED_OUT:
        return True
    if force_on_error and before.status in (STATUS_FAILED, STATUS_TIMED_OUT):
        return True
    age = now - before.checked_at
    return age < timedelta(0) or age >= CLAUDE_READ_INTERVAL - TICK_JITTER


def claude_usage_record(
    tcfg: TargetConfig,
    before: UsageRecord | None,
    state_dir: Path,
    *,
    now: datetime,
    runner: Runner,
    environ: Mapping[str, str],
    platform: str,
) -> UsageRecord:
    """Read the Claude usage once and return what to record."""
    path = _usable_cli(tcfg, platform)
    if path is None:
        return failed_read(before, STATUS_FAILED, now=now)
    status, limits = read_claude_usage(
        path, state_dir, now=now, runner=runner, base_env=environ
    )
    if status != STATUS_OK:
        return failed_read(before, status, now=now)
    return successful_read(limits, now=now, display_name=None)
