"""Usage-read test doubles: invented limits, recorded reads, and Claude usage output."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT / "src"))

from usage_record import (  # noqa: E402 - import follows the sys.path bootstrap above
    KIND_FIVE_HOUR,
    KIND_WEEKLY,
    KIND_WEEKLY_SCOPED,
    STATUS_OK,
    UsageLimit,
    UsageRecord,
)

SAMPLES = _TOOL_ROOT / "samples"
READ_AT = datetime(2026, 1, 1, 13, 30, tzinfo=UTC)
WEEKLY_RESET = datetime(2026, 1, 5, 20, 0, tzinfo=UTC)
FIVE_HOUR_RESET = datetime(2026, 1, 1, 17, 0, tzinfo=UTC)

FIVE_HOUR_LIMIT = UsageLimit(KIND_FIVE_HOUR, "5-hour", 0.9, FIVE_HOUR_RESET)
WEEKLY_LIMIT = UsageLimit(KIND_WEEKLY, "Weekly", 0.65, WEEKLY_RESET)
SCOPED_LIMIT = UsageLimit(KIND_WEEKLY_SCOPED, "Weekly Fable", 0.8, WEEKLY_RESET)


def make_usage(
    *limits: UsageLimit,
    status: str = STATUS_OK,
    read_at: datetime | None = READ_AT,
    checked_at: datetime = READ_AT,
    display_name: str | None = None,
    slow_since: datetime | None = None,
) -> UsageRecord:
    """A recorded usage read holding *limits*."""
    return UsageRecord(status, checked_at, read_at, display_name, limits, slow_since)


def limit_entry(
    kind: object = "weekly_all",
    percent: object = 35,
    *,
    group: object = "weekly",
    resets_at: object = "2026-01-05T20:00:00+00:00",
    scope: object = None,
) -> dict[str, object]:
    """One raw limit entry in the observed shape."""
    return {
        "kind": kind,
        "group": group,
        "percent": percent,
        "resets_at": resets_at,
        "scope": scope,
        "severity": "normal",
        "is_active": True,
    }


def scoped_entry(name: object, percent: object = 20) -> dict[str, object]:
    """A weekly limit scoped to the model called *name*."""
    scope = {"model": {"display_name": name}, "surface": None}
    return limit_entry("weekly_scoped", percent, scope=scope)


def usage_stream(limits: object) -> str:
    """Stream output whose one assistant event reports *limits*."""
    report = {"rate_limits": {"limits": limits}}
    events = (
        {"type": "system", "subtype": "init"},
        {"type": "assistant", "message": {"content": []}, "usage_report": report},
        {"type": "result", "subtype": "success", "is_error": False, "num_turns": 0},
    )
    return "".join(json.dumps(event) + "\n" for event in events)
