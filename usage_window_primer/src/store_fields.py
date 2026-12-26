"""Low-level field, timestamp, and safety validators for `state_store` JSON payloads."""

from __future__ import annotations

import reprlib
import sys
import unicodedata
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

QUOTED_VALUE_MAX_CHARS = 80
_QUOTE = reprlib.Repr()
_QUOTE.maxlevel = 2
_QUOTE.maxstring = QUOTED_VALUE_MAX_CHARS
_QUOTE.maxother = QUOTED_VALUE_MAX_CHARS
_QUOTE.maxlong = QUOTED_VALUE_MAX_CHARS
# Unicode control characters (C0/DEL/C1) and lone surrogates cannot travel in argv/logs.
_UNSAFE_CATEGORIES = frozenset({"Cc", "Cs"})
# Keep stored UTC timestamps at least 2 days from datetime limits so local astimezone()
# can never raise OverflowError in any timezone offset.
_TIMESTAMP_MARGIN = timedelta(days=2)
MIN_UTC_TIMESTAMP = datetime.min.replace(tzinfo=UTC) + _TIMESTAMP_MARGIN
MAX_UTC_TIMESTAMP = datetime.max.replace(tzinfo=UTC) - _TIMESTAMP_MARGIN
_MINUTES_PER_HOUR = 60


class StoreError(Exception):
    """A config or state file exists but does not hold what this tool wrote."""


def has_unsafe_character(text: str) -> bool:
    """Whether *text* holds a control character or a lone surrogate."""
    return any(
        unicodedata.category(character) in _UNSAFE_CATEGORIES for character in text
    )


def quote_bounded(value: object) -> str:
    """*value*'s repr for an error line, cut to about `QUOTED_VALUE_MAX_CHARS`."""
    return _QUOTE.repr(value)


def from_utc_iso(value: object, source: Path | str) -> datetime | None:
    """A stored timestamp as a bounded UTC datetime; `StoreError` naming *source* otherwise."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise StoreError(
            f"{source}: expected a timestamp string, found {quote_bounded(value)}"
        )
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            raise StoreError(
                f"{source}: timestamp {quote_bounded(value)} carries no UTC offset"
            )
        utc = parsed.astimezone(UTC)
    except (ValueError, OverflowError) as exc:
        # Not the ValueError's own text: it quotes the whole value.
        raise StoreError(
            f"{source}: not an ISO 8601 timestamp: {quote_bounded(value)}"
        ) from exc
    if not (MIN_UTC_TIMESTAMP <= utc <= MAX_UTC_TIMESTAMP):
        raise StoreError(
            f"{source}: timestamp out of supported range: {quote_bounded(value)}"
        )
    return utc


def to_utc_iso(moment: datetime | None) -> str | None:
    """*moment* as a UTC ISO 8601 string, or None."""
    return None if moment is None else moment.astimezone(UTC).isoformat()


def require_str(payload: Mapping[str, object], key: str, source: Path | str) -> str:
    """``payload[key]`` as a string; `StoreError` when it is anything else."""
    value = payload.get(key)
    if not isinstance(value, str):
        raise StoreError(
            f"{source}: {key!r} must be a string, found {quote_bounded(value)}"
        )
    return value


def require_safe_str(
    payload: Mapping[str, object], key: str, source: Path | str
) -> str:
    """``payload[key]`` as a string safe for argv/logs; `StoreError` otherwise."""
    value = require_str(payload, key, source)
    if has_unsafe_character(value):
        raise StoreError(
            f"{source}: {key!r} holds a control character or a lone surrogate: "
            f"{quote_bounded(value)}"
        )
    return value


def optional_safe_str(
    payload: Mapping[str, object], key: str, source: Path | str
) -> str | None:
    """``payload[key]`` as a safe string or None; `StoreError` otherwise."""
    return None if payload.get(key) is None else require_safe_str(payload, key, source)


def optional_str(
    payload: Mapping[str, object], key: str, source: Path | str
) -> str | None:
    """``payload[key]`` as a string or None; `StoreError` when it is anything else."""
    return None if payload.get(key) is None else require_str(payload, key, source)


def require_int(payload: Mapping[str, object], key: str, source: Path | str) -> int:
    """``payload[key]`` as an integer (never a bool); `StoreError` otherwise."""
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise StoreError(
            f"{source}: {key!r} must be an integer, found {quote_bounded(value)}"
        )
    return value


def require_non_negative_int(
    payload: Mapping[str, object], key: str, source: Path | str
) -> int:
    """``payload[key]`` as a non-negative integer; `StoreError` otherwise."""
    value = require_int(payload, key, source)
    if value < 0:
        raise StoreError(
            f"{source}: {key!r} must be >= 0, found {quote_bounded(value)}"
        )
    return value


def require_poll_minutes(
    payload: Mapping[str, object], key: str, source: Path | str
) -> int:
    """``payload[key]`` as a positive divisor of 60; `StoreError` otherwise."""
    value = require_int(payload, key, source)
    if value < 1 or _MINUTES_PER_HOUR % value != 0:
        raise StoreError(
            f"{source}: {key!r} must be a positive divisor of 60, "
            f"found {quote_bounded(value)}"
        )
    return value


def require_bool(payload: Mapping[str, object], key: str, source: Path | str) -> bool:
    """``payload[key]`` as a bool; `StoreError` otherwise."""
    value = payload.get(key)
    if not isinstance(value, bool):
        raise StoreError(
            f"{source}: {key!r} must be a boolean, found {quote_bounded(value)}"
        )
    return value


def optional_float(
    payload: Mapping[str, object], key: str, source: Path | str
) -> float | None:
    """``payload[key]`` as a finite float or None; `StoreError` otherwise."""
    value = payload.get(key)
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        # Not isfinite(), which raises on an integer too large for a float; NaN and the
        # infinities fail this comparison too.
        or not abs(value) <= sys.float_info.max
    ):
        raise StoreError(
            f"{source}: {key!r} must be a finite number, found {quote_bounded(value)}"
        )
    return float(value)


def optional_fraction(
    payload: Mapping[str, object], key: str, source: Path | str
) -> float | None:
    """``payload[key]`` as a finite float in ``[0.0, 1.0]`` or None; `StoreError` otherwise."""
    parsed = optional_float(payload, key, source)
    if parsed is not None and not (0.0 <= parsed <= 1.0):
        raise StoreError(
            f"{source}: {key!r} must be in [0.0, 1.0], found {quote_bounded(parsed)}"
        )
    return parsed


def optional_weekly_floor(
    payload: Mapping[str, object], key: str, source: Path | str
) -> float:
    """``payload[key]`` as a weekly floor in ``[0.0, 1.0)`` (default ``0.0``)."""
    parsed = optional_float(payload, key, source)
    if parsed is None:
        return 0.0
    if not (0.0 <= parsed < 1.0):
        raise StoreError(
            f"{source}: {key!r} must be in [0.0, 1.0), found {quote_bounded(parsed)}"
        )
    return parsed
