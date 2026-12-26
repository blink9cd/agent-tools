"""Unit and Hypothesis property tests for parsing Antigravity CLI output."""

from __future__ import annotations

import json
import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT / "src"))

from agy_output import (  # noqa: E402 - import follows the sys.path bootstrap above
    AGY_3P_TARGET,
    AGY_GEMINI_TARGET,
    AgyBucketQuota,
    parse_agy_ping_output,
    parse_agy_usage_json,
)
from ping_output import (  # noqa: E402 - same bootstrap
    OUTCOME_FAILED,
    OUTCOME_LIMITED,
    OUTCOME_OK,
    OUTCOME_SIGNED_OUT,
    OUTCOME_TIMED_OUT,
)

# Deterministic Hypothesis profile matching test_usage_window_primer.py, registered at
# import with deadline=None and HealthCheck.too_slow suppressed so an exploratory fuzz
# run can still override it.
settings.register_profile(
    "deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")

_NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
_FUTURE_5H = _NOW + timedelta(hours=4, minutes=56)
_FUTURE_WEEKLY = _NOW + timedelta(days=5)
_FAR_FUTURE = _NOW + timedelta(hours=6)


def _usage_payload(groups: object) -> str:
    """Serialize a ``command.data.groups`` payload as JSON."""
    return json.dumps({"command": {"data": {"groups": groups}}})


class ParseAgyUsageJsonTest(unittest.TestCase):
    """Parsing ``agy usage --json`` into structured per-target quota snapshots."""

    def test_open_gemini_and_unopened_3p_buckets(self) -> None:
        stdout = _usage_payload(
            [
                {
                    "buckets": [
                        {
                            "id": "gemini-5h",
                            "remaining_fraction": 0.966,
                            "reset_time": _FUTURE_5H.isoformat(),
                        },
                        {
                            "id": "gemini-weekly",
                            "remaining_fraction": 0.88,
                            "reset_time": _FUTURE_WEEKLY.isoformat(),
                        },
                    ]
                },
                {
                    "buckets": [
                        {
                            "id": "3p-5h",
                            "remaining_fraction": 1,
                            "reset_time": "1970-01-01T00:00:00Z",
                        },
                        {
                            "id": "3p-weekly",
                            "remaining_fraction": 0.94,
                            "reset_time": _FUTURE_WEEKLY.isoformat(),
                        },
                    ]
                },
            ]
        )
        snapshot = parse_agy_usage_json(stdout, "", 0, now=_NOW)
        self.assertEqual(snapshot.outcome, "ok")
        self.assertEqual(
            snapshot.buckets[AGY_GEMINI_TARGET],
            AgyBucketQuota(
                five_hour_remaining=0.966,
                five_hour_resets_at=_FUTURE_5H,
                weekly_remaining=0.88,
                weekly_resets_at=_FUTURE_WEEKLY,
            ),
        )
        self.assertEqual(
            snapshot.buckets[AGY_3P_TARGET],
            AgyBucketQuota(
                five_hour_remaining=1.0,
                five_hour_resets_at=None,
                weekly_remaining=0.94,
                weekly_resets_at=_FUTURE_WEEKLY,
            ),
        )

    def test_integer_too_large_for_a_float_reads_as_no_fraction(self) -> None:
        bucket = {
            "id": "3p-5h",
            "remaining_fraction": 10**400,
            "reset_time": _FUTURE_5H.isoformat(),
        }
        snapshot = parse_agy_usage_json(
            _usage_payload([{"buckets": [bucket]}]), "", 0, now=_NOW
        )
        self.assertIsNone(snapshot.buckets[AGY_3P_TARGET].five_hour_remaining)

    def test_missing_remaining_fraction_keeps_valid_future_reset_time(self) -> None:
        stdout = _usage_payload(
            [
                {
                    "buckets": [
                        {
                            "id": "gemini-5h",
                            "reset_time": _FUTURE_5H.isoformat(),
                        }
                    ]
                }
            ]
        )
        snapshot = parse_agy_usage_json(stdout, "", 0, now=_NOW)
        bucket = snapshot.buckets[AGY_GEMINI_TARGET]
        self.assertIsNone(bucket.five_hour_remaining)
        self.assertEqual(bucket.five_hour_resets_at, _FUTURE_5H)

    def test_full_five_hour_bucket_ignores_floating_reset_time(self) -> None:
        """An unused 5h bucket (100% remaining) reports a floating now+5h reset_time."""
        stdout = _usage_payload(
            [
                {
                    "buckets": [
                        {
                            "id": "gemini-5h",
                            "remaining_fraction": 1.0,
                            "reset_time": _FUTURE_5H.isoformat(),
                        },
                        {
                            "id": "gemini-weekly",
                            "remaining_fraction": 1.0,
                            "reset_time": _FUTURE_WEEKLY.isoformat(),
                        },
                    ]
                }
            ]
        )
        snapshot = parse_agy_usage_json(stdout, "", 0, now=_NOW)
        self.assertEqual(snapshot.outcome, "ok")
        self.assertEqual(
            snapshot.buckets[AGY_GEMINI_TARGET],
            AgyBucketQuota(
                five_hour_remaining=1.0,
                five_hour_resets_at=None,
                weekly_remaining=1.0,
                weekly_resets_at=_FUTURE_WEEKLY,
            ),
        )

    def test_untrusted_far_future_five_hour_reset_time_is_rejected(self) -> None:
        stdout = _usage_payload(
            [
                {
                    "buckets": [
                        {
                            "id": "gemini-5h",
                            "remaining_fraction": 0.9,
                            "reset_time": _FAR_FUTURE.isoformat(),
                        }
                    ]
                }
            ]
        )
        snapshot = parse_agy_usage_json(stdout, "", 0, now=_NOW)
        self.assertEqual(snapshot.outcome, "ok")
        self.assertIsNone(snapshot.buckets[AGY_GEMINI_TARGET].five_hour_resets_at)
        self.assertEqual(snapshot.buckets[AGY_GEMINI_TARGET].five_hour_remaining, 0.9)

    def test_weekly_reset_time_beyond_366_days_is_rejected(self) -> None:
        at_bound = _NOW + timedelta(days=366)
        past_bound = _NOW + timedelta(days=366, seconds=1)
        stdout = _usage_payload(
            [
                {
                    "buckets": [
                        {
                            "id": "gemini-weekly",
                            "remaining_fraction": 0.8,
                            "reset_time": at_bound.isoformat(),
                        },
                        {
                            "id": "3p-weekly",
                            "remaining_fraction": 0.7,
                            "reset_time": past_bound.isoformat(),
                        },
                    ]
                }
            ]
        )
        snapshot = parse_agy_usage_json(stdout, "", 0, now=_NOW)
        self.assertEqual(snapshot.buckets[AGY_GEMINI_TARGET].weekly_resets_at, at_bound)
        self.assertIsNone(snapshot.buckets[AGY_3P_TARGET].weekly_resets_at)

    def test_past_and_equal_reset_times_read_as_none(self) -> None:
        stdout = _usage_payload(
            [
                {
                    "buckets": [
                        {
                            "id": "gemini-5h",
                            "remaining_fraction": 0.5,
                            "reset_time": _NOW.isoformat(),
                        },
                        {
                            "id": "3p-5h",
                            "remaining_fraction": 0.5,
                            "reset_time": (_NOW - timedelta(minutes=1)).isoformat(),
                        },
                    ]
                }
            ]
        )
        snapshot = parse_agy_usage_json(stdout, "", 0, now=_NOW)
        self.assertIsNone(snapshot.buckets[AGY_GEMINI_TARGET].five_hour_resets_at)
        self.assertIsNone(snapshot.buckets[AGY_3P_TARGET].five_hour_resets_at)

    def test_invalid_fractions_and_reset_times_read_as_none(self) -> None:
        for bad_fraction, bad_reset in (
            (True, "not-a-date"),
            (-0.1, "2026-12-13T15:00:00"),
            (1.1, 12345),
            ("0.5", None),
            (0.5, "9999-12-31T23:59:59-01:00"),
            (0.5, "0001-01-01T00:00:00+01:00"),
        ):
            with self.subTest(bad_fraction=bad_fraction, bad_reset=bad_reset):
                stdout = _usage_payload(
                    [
                        {
                            "buckets": [
                                {
                                    "id": "gemini-5h",
                                    "remaining_fraction": bad_fraction,
                                    "reset_time": bad_reset,
                                }
                            ]
                        }
                    ]
                )
                snapshot = parse_agy_usage_json(stdout, "", 0, now=_NOW)
                bucket = snapshot.buckets[AGY_GEMINI_TARGET]
                if (
                    not isinstance(bad_fraction, float)
                    or not 0.0 <= bad_fraction <= 1.0
                ):
                    self.assertIsNone(bucket.five_hour_remaining)
                self.assertIsNone(bucket.five_hour_resets_at)

    def test_non_finite_fraction_reads_as_none(self) -> None:
        # JSON does not forbid NaN/Infinity in Python's stdlib json.loads.
        stdout = (
            '{"command": {"data": {"groups": [{"buckets": '
            '[{"id": "gemini-5h", "remaining_fraction": NaN, '
            '"reset_time": "1970-01-01T00:00:00Z"}]}]}}}'
        )
        snapshot = parse_agy_usage_json(stdout, "", 0, now=_NOW)
        self.assertIsNone(snapshot.buckets[AGY_GEMINI_TARGET].five_hour_remaining)

    def test_malformed_group_and_bucket_entries_are_skipped(self) -> None:
        stdout = _usage_payload(
            [
                "not-a-group",
                {"buckets": "not-a-list"},
                {
                    "buckets": [
                        "not-a-bucket",
                        {"id": "unknown-bucket", "remaining_fraction": 0.5},
                        {
                            "id": "gemini-5h",
                            "remaining_fraction": 0.75,
                            "reset_time": _FUTURE_5H.isoformat(),
                        },
                    ]
                },
            ]
        )
        snapshot = parse_agy_usage_json(stdout, "", 0, now=_NOW)
        self.assertEqual(snapshot.outcome, "ok")
        self.assertEqual(list(snapshot.buckets), [AGY_GEMINI_TARGET])
        self.assertEqual(snapshot.buckets[AGY_GEMINI_TARGET].five_hour_remaining, 0.75)

    def test_signed_out_stderr_markers_classify_as_signed_out(self) -> None:
        for stderr in (
            "Error: not logged in",
            "Login required to query usage",
            "RPC failed: UNAUTHENTICATED",
            "Please sign in first",
        ):
            with self.subTest(stderr=stderr):
                snapshot = parse_agy_usage_json("", stderr, 1, now=_NOW)
                self.assertEqual(snapshot.outcome, "signed_out")
                self.assertEqual(snapshot.buckets, {})
                self.assertIn("exit 1:", snapshot.detail)

    def test_nonzero_exit_without_auth_marker_is_failed(self) -> None:
        snapshot = parse_agy_usage_json("", "connection refused\n", 1, now=_NOW)
        self.assertEqual(snapshot.outcome, "failed")
        self.assertEqual(snapshot.detail, "exit 1: connection refused")

        empty = parse_agy_usage_json("", "", 2, now=_NOW)
        self.assertEqual(empty.outcome, "failed")
        self.assertEqual(empty.detail, "exit 2: agy usage failed")

    def test_unparseable_or_missing_groups_on_exit_zero(self) -> None:
        bad_json = parse_agy_usage_json("{truncated", "", 0, now=_NOW)
        self.assertEqual(bad_json.outcome, "failed")
        self.assertEqual(bad_json.detail, "unparseable usage JSON")

        signed_out = parse_agy_usage_json("Please sign in", "", 0, now=_NOW)
        self.assertEqual(signed_out.outcome, "signed_out")

        non_dict = parse_agy_usage_json("[1, 2]", "", 0, now=_NOW)
        self.assertEqual(non_dict.outcome, "failed")

        missing_groups = parse_agy_usage_json('{"command": {}}', "", 0, now=_NOW)
        self.assertEqual(missing_groups.outcome, "failed")
        self.assertEqual(
            missing_groups.detail, "missing command.data.groups in usage JSON"
        )

        bad_command = parse_agy_usage_json('{"command": "oops"}', "", 0, now=_NOW)
        self.assertEqual(bad_command.outcome, "failed")

        bad_data = parse_agy_usage_json(
            '{"command": {"data": "oops"}}', "", 0, now=_NOW
        )
        self.assertEqual(bad_data.outcome, "failed")

        bad_groups = parse_agy_usage_json(
            '{"command": {"data": {"groups": "oops"}}}', "", 0, now=_NOW
        )
        self.assertEqual(bad_groups.outcome, "failed")


class ParseAgyPingOutputTest(unittest.TestCase):
    """Classifying one ``agy --print --output-format json`` ping."""

    def test_clean_exit_with_ok_json_is_ok(self) -> None:
        outcome = parse_agy_ping_output('{"result": "ok"}', "", 0)
        self.assertEqual(outcome.kind, OUTCOME_OK)
        self.assertIsNone(outcome.resets_at)

    def test_clean_exit_with_plain_stdout_is_ok(self) -> None:
        outcome = parse_agy_ping_output("ok\n", "", 0)
        self.assertEqual(outcome.kind, OUTCOME_OK)

    def test_limited_stderr_and_json_error_classify_as_limited(self) -> None:
        from_stderr = parse_agy_ping_output("", "Error: rate limit exceeded", 1)
        self.assertEqual(from_stderr.kind, OUTCOME_LIMITED)
        self.assertIsNone(from_stderr.resets_at)
        self.assertIn("exit 1:", from_stderr.detail)

        from_json = parse_agy_ping_output(
            json.dumps({"is_error": True, "result": "Quota exceeded for bucket"}),
            "",
            0,
        )
        self.assertEqual(from_json.kind, OUTCOME_LIMITED)
        self.assertEqual(from_json.detail, "CLI error: Quota exceeded for bucket")

    def test_signed_out_stderr_and_json_error_classify_as_signed_out(self) -> None:
        from_stderr = parse_agy_ping_output("", "login required", 1)
        self.assertEqual(from_stderr.kind, OUTCOME_SIGNED_OUT)

        from_json = parse_agy_ping_output(
            json.dumps({"error": "unauthenticated request"}), "", 0
        )
        self.assertEqual(from_json.kind, OUTCOME_SIGNED_OUT)
        self.assertEqual(from_json.detail, "CLI error: unauthenticated request")

    def test_json_error_variants_and_generic_failures(self) -> None:
        dict_error = parse_agy_ping_output(
            json.dumps({"error": {"message": "backend boom"}}), "", 0
        )
        self.assertEqual(dict_error.kind, OUTCOME_FAILED)
        self.assertIn("backend boom", dict_error.detail)

        dict_error_no_msg = parse_agy_ping_output(
            json.dumps({"error": {"code": 500}}), "", 0
        )
        self.assertEqual(dict_error_no_msg.kind, OUTCOME_FAILED)
        self.assertIn('"code": 500', dict_error_no_msg.detail)

        non_dict_json = parse_agy_ping_output("[1, 2]", "", 0)
        self.assertEqual(non_dict_json.kind, OUTCOME_OK)

        empty_is_error = parse_agy_ping_output(json.dumps({"is_error": True}), "", 0)
        self.assertEqual(empty_is_error.kind, OUTCOME_FAILED)
        self.assertEqual(empty_is_error.detail, "CLI error: agy ping failed")

        timeout = parse_agy_ping_output("", "timed out after 120s", 124)
        self.assertEqual(timeout.kind, OUTCOME_TIMED_OUT)
        self.assertEqual(timeout.detail, "exit 124: timed out after 120s")

        empty_fail = parse_agy_ping_output("", "", 2)
        self.assertEqual(empty_fail.kind, OUTCOME_FAILED)
        self.assertEqual(empty_fail.detail, "exit 2: agy ping failed")


class AgyOutputFuzzTest(unittest.TestCase):
    """Hypothesis property tests proving both Antigravity parsers never crash or trust bad bounds."""

    @given(st.text(), st.text(), st.integers(-1, 255))
    @example(
        _usage_payload(
            [
                {
                    "buckets": [
                        {
                            "id": "gemini-5h",
                            "remaining_fraction": 0.966,
                            "reset_time": _FAR_FUTURE.isoformat(),
                        }
                    ]
                }
            ]
        ),
        "",
        0,
    )
    @example(
        _usage_payload(
            [
                {
                    "buckets": [
                        {
                            "id": "gemini-5h",
                            "remaining_fraction": 1.0,
                            "reset_time": _FUTURE_5H.isoformat(),
                        }
                    ]
                }
            ]
        ),
        "",
        0,
    )
    def test_fuzz_parse_agy_usage_json(
        self, stdout: str, stderr: str, exit_code: int
    ) -> None:
        snapshot = parse_agy_usage_json(stdout, stderr, exit_code, now=_NOW)
        self.assertIn(snapshot.outcome, ("ok", "signed_out", "failed", "timed_out"))
        latest = _NOW + timedelta(hours=5, minutes=15)
        for bucket in snapshot.buckets.values():
            if bucket.five_hour_remaining is not None:
                self.assertGreaterEqual(bucket.five_hour_remaining, 0.0)
                self.assertLessEqual(bucket.five_hour_remaining, 1.0)
                if bucket.five_hour_remaining == 1.0:
                    self.assertIsNone(bucket.five_hour_resets_at)
            if bucket.weekly_remaining is not None:
                self.assertGreaterEqual(bucket.weekly_remaining, 0.0)
                self.assertLessEqual(bucket.weekly_remaining, 1.0)
            if bucket.five_hour_resets_at is not None:
                self.assertGreater(bucket.five_hour_resets_at, _NOW)
                self.assertLessEqual(bucket.five_hour_resets_at, latest)

    @given(st.text(), st.text(), st.integers(-1, 255))
    @example('{"is_error": true, "result": "rate limit"}', "", 0)
    def test_fuzz_parse_agy_ping_output(
        self, stdout: str, stderr: str, exit_code: int
    ) -> None:
        outcome = parse_agy_ping_output(stdout, stderr, exit_code)
        self.assertIn(
            outcome.kind,
            (
                OUTCOME_OK,
                OUTCOME_LIMITED,
                OUTCOME_FAILED,
                OUTCOME_SIGNED_OUT,
                OUTCOME_TIMED_OUT,
            ),
        )
        self.assertIsNone(outcome.resets_at)
        self.assertIsInstance(outcome.detail, str)


if __name__ == "__main__":
    unittest.main()
