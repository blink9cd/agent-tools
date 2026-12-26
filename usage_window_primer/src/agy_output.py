"""Parse Antigravity CLI ``agy usage --json`` and ``agy --print`` output.

Both parsers treat external CLI output as untrusted data and never raise. Five-hour
window ends are validated with ``window_rules.trusted_window_end`` so a stale epoch
sentinel (``1970-01-01T00:00:00Z``), a floating ``now + 5h`` placeholder on an unused
100%-remaining bucket, or an implausible far-future timestamp can never freeze priming.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Final, Literal

from agy_names import third_party_name
from ping_output import (
    OUTCOME_FAILED,
    OUTCOME_LIMITED,
    OUTCOME_OK,
    OUTCOME_SIGNED_OUT,
    OUTCOME_TIMED_OUT,
    PingOutcome,
)
from process_run import TIMEOUT_EXIT_CODE
from window_rules import trusted_window_end

AGY_GEMINI_TARGET: Final = "agy_gemini"
AGY_3P_TARGET: Final = "agy_3p"

# Reset timestamps at or before this sentinel indicate an unopened bucket (observed as
# 1970-01-01T00:00:00Z on an unused 3p-5h bucket).
_EPOCH_SENTINEL: Final = datetime(1970, 1, 2, 0, 0, tzinfo=UTC)
_MAX_NON_FIVE_HOUR_HORIZON: Final = timedelta(days=366)
_DETAIL_MAX_CHARS: Final = 200

_AUTH_ERROR_MARKERS: Final[tuple[str, ...]] = (
    "not logged in",
    "login required",
    "unauthenticated",
    "sign in",
    "authentication required",
    "oauth session expired",
)

_RATE_LIMIT_MARKERS: Final[tuple[str, ...]] = (
    "rate limit",
    "quota exceeded",
    "usage limit",
    "too many requests",
    "resource_exhausted",
    "resource exhausted",
)

# Maps observed ``agy usage --json`` bucket IDs to (target_id, slot).
_BUCKET_MAP: Final[dict[str, tuple[str, Literal["five_hour", "weekly"]]]] = {
    "gemini-5h": (AGY_GEMINI_TARGET, "five_hour"),
    "gemini-weekly": (AGY_GEMINI_TARGET, "weekly"),
    "3p-5h": (AGY_3P_TARGET, "five_hour"),
    "3p-weekly": (AGY_3P_TARGET, "weekly"),
}


@dataclass(frozen=True)
class AgyBucketQuota:
    """Five-hour and weekly quota facts for one Antigravity target."""

    five_hour_remaining: float | None
    five_hour_resets_at: datetime | None
    weekly_remaining: float | None
    weekly_resets_at: datetime | None


@dataclass(frozen=True)
class AgyUsageSnapshot:
    """Classified result of one ``agy usage --json`` probe."""

    outcome: Literal["ok", "signed_out", "failed", "timed_out"]
    buckets: dict[str, AgyBucketQuota]
    detail: str
    # Named after the models the third-party quota covers; None when they are unreadable.
    third_party_name: str | None = None


def _has_marker(text: str, markers: tuple[str, ...]) -> bool:
    """Whether *text* contains any marker in *markers* (case-insensitive)."""
    lowered = text.lower()
    return any(marker in lowered for marker in markers)


def _bounded_exit_detail(
    exit_code: int, stderr: str, stdout: str, fallback: str
) -> str:
    """Format a bounded diagnostic detail for a non-zero exit."""
    snippet = (stderr.strip() or stdout.strip())[:_DETAIL_MAX_CHARS]
    return f"exit {exit_code}: {snippet or fallback}"


def _parse_fraction(value: object) -> float | None:
    """Return *value* as a float in ``[0.0, 1.0]``, or None if invalid."""
    # bool is an int subclass: JSON true/false must not read as 1.0/0.0.
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    # Compared before converting: float() raises on an integer too large for it, and NaN
    # fails every comparison.
    return float(value) if 0.0 <= value <= 1.0 else None


def parse_reset_time(
    value: object, *, now: datetime, validate_five_hour: bool
) -> datetime | None:
    """Parse a UTC ISO 8601 reset timestamp, rejecting sentinels and invalid bounds."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            return None
        utc_dt = parsed.astimezone(UTC)
    except (ValueError, OverflowError):
        return None
    if utc_dt <= _EPOCH_SENTINEL or utc_dt <= now:
        return None
    if validate_five_hour:
        return trusted_window_end(PingOutcome(OUTCOME_OK, utc_dt, ""), now).resets_at
    if utc_dt - now > _MAX_NON_FIVE_HOUR_HORIZON:
        return None
    return utc_dt


def _extract_groups(payload: dict[str, object]) -> list[object] | None:
    """Return ``payload['command']['data']['groups']`` when it is a list, else None."""
    command = payload.get("command")
    if not isinstance(command, dict):
        return None
    data = command.get("data")
    if not isinstance(data, dict):
        return None
    groups = data.get("groups")
    if not isinstance(groups, list):
        return None
    return groups


def _collect_buckets(
    groups: list[object], *, now: datetime
) -> dict[str, AgyBucketQuota]:
    """Index known Antigravity buckets from ``command.data.groups`` by target ID."""
    slots: dict[str, dict[str, float | datetime | None]] = {}
    for group in groups:
        if not isinstance(group, dict):
            continue
        entries = group.get("buckets")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            bucket_id = entry.get("id")
            if not isinstance(bucket_id, str) or bucket_id not in _BUCKET_MAP:
                continue
            target_id, kind = _BUCKET_MAP[bucket_id]
            target_slots = slots.setdefault(
                target_id,
                {
                    "five_hour_remaining": None,
                    "five_hour_resets_at": None,
                    "weekly_remaining": None,
                    "weekly_resets_at": None,
                },
            )
            remaining = _parse_fraction(entry.get("remaining_fraction"))
            target_slots[f"{kind}_remaining"] = remaining
            # An unopened 5-hour bucket reports either an epoch sentinel (3p-5h) or a
            # floating now+5h reset_time with remaining_fraction == 1.0 (gemini-5h).
            if kind == "five_hour" and remaining == 1.0:
                target_slots[f"{kind}_resets_at"] = None
            else:
                target_slots[f"{kind}_resets_at"] = parse_reset_time(
                    entry.get("reset_time"),
                    now=now,
                    validate_five_hour=(kind == "five_hour"),
                )
    result: dict[str, AgyBucketQuota] = {}
    for target_id, target_slots in slots.items():
        five_rem = target_slots["five_hour_remaining"]
        five_res = target_slots["five_hour_resets_at"]
        week_rem = target_slots["weekly_remaining"]
        week_res = target_slots["weekly_resets_at"]
        result[target_id] = AgyBucketQuota(
            five_hour_remaining=five_rem if isinstance(five_rem, float) else None,
            five_hour_resets_at=five_res if isinstance(five_res, datetime) else None,
            weekly_remaining=week_rem if isinstance(week_rem, float) else None,
            weekly_resets_at=week_res if isinstance(week_res, datetime) else None,
        )
    return result


# fuzz-target
def parse_agy_usage_json(
    stdout: str, stderr: str, exit_code: int, *, now: datetime
) -> AgyUsageSnapshot:
    """Parse ``agy usage --json`` output into an ``AgyUsageSnapshot``. Never raises."""
    if exit_code != 0:
        detail = _bounded_exit_detail(exit_code, stderr, stdout, "agy usage failed")
        if _has_marker(f"{stderr}\n{stdout}", _AUTH_ERROR_MARKERS):
            return AgyUsageSnapshot("signed_out", {}, detail)
        timed_out = exit_code == TIMEOUT_EXIT_CODE
        return AgyUsageSnapshot("timed_out" if timed_out else "failed", {}, detail)

    try:
        payload = json.loads(stdout)
    except (ValueError, RecursionError):
        if _has_marker(f"{stderr}\n{stdout}", _AUTH_ERROR_MARKERS):
            return AgyUsageSnapshot(
                "signed_out",
                {},
                (stderr.strip() or stdout.strip())[:_DETAIL_MAX_CHARS],
            )
        return AgyUsageSnapshot("failed", {}, "unparseable usage JSON")

    if not isinstance(payload, dict):
        return AgyUsageSnapshot("failed", {}, "unparseable usage JSON")

    groups = _extract_groups(payload)
    if groups is None:
        return AgyUsageSnapshot(
            "failed", {}, "missing command.data.groups in usage JSON"
        )

    return AgyUsageSnapshot(
        "ok",
        _collect_buckets(groups, now=now),
        "usage snapshot parsed",
        third_party_name(groups),
    )


def _extract_json_error(stdout: str) -> str | None:
    """Return error text from a JSON object on stdout, or None if not an error object."""
    try:
        payload = json.loads(stdout)
    except (ValueError, RecursionError):
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if isinstance(error, str) and error.strip():
        return error.strip()
    if isinstance(error, dict):
        message = error.get("message")
        if isinstance(message, str) and message.strip():
            return message.strip()
        return json.dumps(error, sort_keys=True)
    if payload.get("is_error") is True:
        result = payload.get("result")
        if isinstance(result, str) and result.strip():
            return result.strip()
        return ""
    return None


# fuzz-target
def parse_agy_ping_output(stdout: str, stderr: str, exit_code: int) -> PingOutcome:
    """Classify one ``agy --print --output-format json`` ping. Never raises."""
    json_error = _extract_json_error(stdout)
    if exit_code != 0 or json_error is not None:
        if json_error:
            evidence = json_error
        elif json_error is not None:
            evidence = stderr.strip()
        else:
            evidence = stderr.strip() or stdout.strip()
        body = evidence[:_DETAIL_MAX_CHARS] or "agy ping failed"
        detail = f"exit {exit_code}: {body}" if exit_code != 0 else f"CLI error: {body}"
        combined = f"{json_error or ''}\n{stderr}\n{stdout}"
        if _has_marker(combined, _AUTH_ERROR_MARKERS):
            return PingOutcome(OUTCOME_SIGNED_OUT, None, detail)
        if _has_marker(combined, _RATE_LIMIT_MARKERS):
            return PingOutcome(OUTCOME_LIMITED, None, detail)
        timed_out = exit_code == TIMEOUT_EXIT_CODE
        kind = OUTCOME_TIMED_OUT if timed_out else OUTCOME_FAILED
        return PingOutcome(kind, None, detail)
    return PingOutcome(OUTCOME_OK, None, "ping succeeded")
