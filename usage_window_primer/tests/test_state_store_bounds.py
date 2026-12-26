"""Bounds and overflow validation tests for `state_store`."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT / "src"))

from state_store import (  # noqa: E402 - import follows the sys.path bootstrap above
    DEFAULT_MODELS,
    DEFAULT_PROMPT,
    SCHEMA_VERSION,
    StoreError,
    parse_config,
    parse_state,
)


def _v2_config(*, poll_minutes: int = 5, start: str | None = None) -> dict[str, object]:
    """Minimal valid v2 config payload for bounds tests."""
    return {
        "format": SCHEMA_VERSION,
        "poll_minutes": poll_minutes,
        "start": start,
        "targets": {
            "claude": {
                "enabled": True,
                "binary_path": "/opt/bin/claude",
                "model": DEFAULT_MODELS["claude"],
                "prompt": DEFAULT_PROMPT,
                "weekly_floor": 0.0,
            }
        },
    }


def _v2_state(**target_overrides: object) -> dict[str, object]:
    """Minimal valid v2 state payload for bounds tests."""
    target: dict[str, object] = {
        "window_ends_at": None,
        "window_end_source": None,
        "last_ping_at": None,
        "last_attempt_at": None,
        "last_outcome": None,
        "consecutive_failures": 0,
        "signed_out_since": None,
        "five_hour_remaining": None,
        "weekly_remaining": None,
        "weekly_resets_at": None,
    }
    target.update(target_overrides)
    return {"format": SCHEMA_VERSION, "targets": {"claude": target}}


class StateStoreBoundsTest(unittest.TestCase):
    """Out-of-range timestamps, fractions, failure counts, and poll intervals are rejected."""

    def test_timestamps_overflowing_or_near_datetime_limits_are_refused(self) -> None:
        bad_timestamps = (
            "0001-01-01T00:00:00+01:00",  # overflows UTC normalization
            "9999-12-31T23:59:59-01:00",  # overflows UTC normalization
            "0001-01-02T00:00:00+00:00",  # within 2 days of datetime.min
            "9999-12-30T12:00:00+00:00",  # within 2 days of datetime.max
        )
        for bad in bad_timestamps:
            with (
                self.subTest(timestamp=bad),
                self.assertRaises(StoreError),
            ):
                parse_config(_v2_config(start=bad))

    def test_valid_non_utc_offset_timestamp_normalizes_to_utc(self) -> None:
        cfg = parse_config(_v2_config(start="2026-06-01T12:00:00+02:00"))
        assert cfg.start is not None
        self.assertEqual(cfg.start.hour, 10)
        self.assertEqual(cfg.start.utcoffset().total_seconds(), 0)  # type: ignore[union-attr]

    def test_quota_fractions_outside_unit_interval_are_refused(self) -> None:
        for field_name in ("five_hour_remaining", "weekly_remaining"):
            # The last is a valid JSON integer too large for a float to hold.
            for bad in (-0.01, 1.01, -100.0, 2.0, 10**400):
                with (
                    self.subTest(field=field_name, value=bad),
                    self.assertRaises(StoreError),
                ):
                    parse_state(_v2_state(**{field_name: bad}))

    def test_quota_fractions_at_unit_interval_edges_are_accepted(self) -> None:
        state = parse_state(_v2_state(five_hour_remaining=0.0, weekly_remaining=1.0))
        self.assertEqual(state.targets["claude"].five_hour_remaining, 0.0)
        self.assertEqual(state.targets["claude"].weekly_remaining, 1.0)

    def test_negative_consecutive_failures_is_refused(self) -> None:
        with self.assertRaises(StoreError):
            parse_state(_v2_state(consecutive_failures=-1))

    def test_invalid_poll_minutes_is_refused_in_v1_and_v2(self) -> None:
        for bad in (0, -5, 7, 11, 61, 120):
            with (
                self.subTest(version=2, poll_minutes=bad),
                self.assertRaises(StoreError),
            ):
                parse_config(_v2_config(poll_minutes=bad))
            v1_payload: dict[str, object] = {
                "format": 1,
                "poll_minutes": bad,
                "start": None,
                "model": "haiku",
                "prompt": DEFAULT_PROMPT,
                "claude_path": "/opt/bin/claude",
            }
            with (
                self.subTest(version=1, poll_minutes=bad),
                self.assertRaises(StoreError),
            ):
                parse_config(v1_payload)


if __name__ == "__main__":
    unittest.main()
