"""The last usage read of one target, as ``state.json`` keeps it beside the ping fields.

A usage read says how much of a subscription is left. It is independent of priming: it
never opens a window, and nothing here is consulted when a tick decides whether to ping.
The menu-bar tray reads the same object, so its shape is a contract:

* ``checked_at`` is the last attempt, whatever its result; ``read_at`` is the last one that
  succeeded, and ``limits`` and ``display_name`` come from it;
* a read that did not succeed changes only ``status``, ``checked_at`` and the ``slow_``
  fields;
* ``slow_since`` is the first of the current run of reads that timed out, else None;
* ``slow_counted_from`` is set by a slow read after a gap in checking, such as a night
  asleep: the hour a slow read may last is counted from it (`check_gap`);
* a read that timed out leaves a failed or signed-out status alone: it did not learn
  whether that is over, and a signed-out one's numbers may be another account's;
* ``limits`` run five_hour, weekly, weekly_scoped, at most `MAX_LIMITS` of them.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Final

from store_fields import (
    StoreError,
    from_utc_iso,
    optional_fraction,
    quote_bounded,
    require_str,
    to_utc_iso,
)

STATUS_OK: Final = "ok"
STATUS_SIGNED_OUT: Final = "signed_out"
STATUS_FAILED: Final = "failed"
STATUS_TIMED_OUT: Final = "timed_out"
_STATUSES: Final = frozenset(
    {STATUS_OK, STATUS_SIGNED_OUT, STATUS_FAILED, STATUS_TIMED_OUT}
)

KIND_FIVE_HOUR: Final = "five_hour"
KIND_WEEKLY: Final = "weekly"
KIND_WEEKLY_SCOPED: Final = "weekly_scoped"
# In the order every reader shows them.
_KIND_ORDER: Final = (KIND_FIVE_HOUR, KIND_WEEKLY, KIND_WEEKLY_SCOPED)

LABEL_FIVE_HOUR: Final = "5-hour"
LABEL_WEEKLY: Final = "Weekly"
LABEL_MAX_CHARS: Final = 40
MAX_LIMITS: Final = 8


@dataclass(frozen=True)
class UsageLimit:
    """One limit: its kind, its label, the fraction left, and when it resets."""

    kind: str
    label: str
    remaining: float
    resets_at: datetime | None


@dataclass(frozen=True)
class UsageRecord:
    """What the usage reads of one target have established (see the module docstring)."""

    status: str
    checked_at: datetime
    read_at: datetime | None
    display_name: str | None
    limits: tuple[UsageLimit, ...]
    slow_since: datetime | None = None
    slow_counted_from: datetime | None = None


def bounded_label(text: str) -> str:
    """*text* as one printable line of at most `LABEL_MAX_CHARS`; may come back empty."""
    printable = "".join(c if c.isprintable() else " " for c in text)
    return " ".join(printable.split())[:LABEL_MAX_CHARS].strip()


def successful_read(
    limits: Iterable[UsageLimit], *, now: datetime, display_name: str | None
) -> UsageRecord:
    """The record of a read that found *limits*, put in the documented order and bound."""
    ordered = sorted(limits, key=lambda limit: _KIND_ORDER.index(limit.kind))
    return UsageRecord(STATUS_OK, now, now, display_name, tuple(ordered[:MAX_LIMITS]))


def failed_read(
    before: UsageRecord | None, status: str, *, now: datetime
) -> UsageRecord:
    """The record of a read that ended in *status*, keeping what *before* last read."""
    slow = status == STATUS_TIMED_OUT
    if before is None:
        return UsageRecord(status, now, None, None, (), now if slow else None)
    if slow and before.status in (STATUS_FAILED, STATUS_SIGNED_OUT):
        status = before.status
    slow_since = (before.slow_since or now) if slow else None
    return replace(
        before,
        status=status,
        checked_at=now,
        slow_since=slow_since,
        slow_counted_from=before.slow_counted_from if slow else None,
    )


def _require_label(payload: Mapping[str, object], key: str, source: Path | str) -> str:
    """``payload[key]`` when it is already a label `bounded_label` would leave alone."""
    value = require_str(payload, key, source)
    if not value or bounded_label(value) != value:
        raise StoreError(
            f"{source}: {key!r} must be printable and at most {LABEL_MAX_CHARS} "
            f"characters, found {quote_bounded(value)}"
        )
    return value


def _parse_limit(payload: object, source: Path | str) -> UsageLimit:
    """One entry of ``limits``; `StoreError` when it is not what this tool wrote."""
    if not isinstance(payload, dict):
        raise StoreError(
            f"{source}: a usage limit must be an object, found {quote_bounded(payload)}"
        )
    kind = require_str(payload, "kind", source)
    if kind not in _KIND_ORDER:
        raise StoreError(f"{source}: unknown usage limit kind {quote_bounded(kind)}")
    remaining = optional_fraction(payload, "remaining", source)
    if remaining is None:
        raise StoreError(f"{source}: a usage limit has no 'remaining'")
    label = _require_label(payload, "label", source)
    resets_at = from_utc_iso(payload.get("resets_at"), source)
    return UsageLimit(kind, label, remaining, resets_at)


def _parse_limits(value: object, source: Path | str) -> tuple[UsageLimit, ...]:
    """The ``limits`` list; `StoreError` when it is not a list of at most `MAX_LIMITS`."""
    if not isinstance(value, list) or len(value) > MAX_LIMITS:
        raise StoreError(
            f"{source}: 'limits' must be a list of at most {MAX_LIMITS}, "
            f"found {quote_bounded(value)}"
        )
    return tuple(_parse_limit(entry, source) for entry in value)


def parse_usage(payload: object, source: Path | str) -> UsageRecord | None:
    """One target's stored ``usage``; None when it was never read."""
    if payload is None:
        return None
    if not isinstance(payload, dict):
        raise StoreError(
            f"{source}: 'usage' must be an object, found {quote_bounded(payload)}"
        )
    status = require_str(payload, "status", source)
    checked_at = from_utc_iso(payload.get("checked_at"), source)
    if checked_at is None:
        raise StoreError(f"{source}: 'usage' needs a 'checked_at'")
    named = payload.get("display_name") is not None
    return UsageRecord(
        # A status from a later build is no reading this one can vouch for.
        status=status if status in _STATUSES else STATUS_FAILED,
        checked_at=checked_at,
        read_at=from_utc_iso(payload.get("read_at"), source),
        display_name=_require_label(payload, "display_name", source) if named else None,
        limits=_parse_limits(payload.get("limits"), source),
        # Absent in a file written before a timeout was told apart from a failure.
        slow_since=from_utc_iso(payload.get("slow_since"), source),
        # Absent in a file written before a gap in checking was told apart from slowness.
        slow_counted_from=from_utc_iso(payload.get("slow_counted_from"), source),
    )


def usage_payload(usage: UsageRecord | None) -> dict[str, object] | None:
    """*usage* as the JSON object `parse_usage` reads back, or None."""
    if usage is None:
        return None
    return {
        "status": usage.status,
        "checked_at": to_utc_iso(usage.checked_at),
        "read_at": to_utc_iso(usage.read_at),
        "display_name": usage.display_name,
        "limits": [
            {
                "kind": limit.kind,
                "label": limit.label,
                "remaining": limit.remaining,
                "resets_at": to_utc_iso(limit.resets_at),
            }
            for limit in usage.limits
        ],
        "slow_since": to_utc_iso(usage.slow_since),
        "slow_counted_from": to_utc_iso(usage.slow_counted_from),
    }
