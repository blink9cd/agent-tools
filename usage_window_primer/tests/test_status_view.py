"""Tests for `status_view`: log-line formatting/parsing and multi-target status output."""

from __future__ import annotations

import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT / "src"))

from state_store import (  # noqa: E402 - import follows the sys.path bootstrap above
    DEFAULT_MODELS,
    DEFAULT_PROMPT,
    EMPTY_STATE,
    EMPTY_TARGET_STATE,
    TARGET_IDS,
    PrimerConfig,
    PrimerState,
    TargetConfig,
    TargetState,
)
from status_view import (  # noqa: E402 - same bootstrap
    LOG_DETAIL_MAX_CHARS,
    ParsedLogLine,
    format_local,
    format_log_line,
    format_status,
    parse_log_line,
)
from window_rules import OUTCOME_WEEKLY_GUARDED  # noqa: E402 - same bootstrap

_NOW = datetime(2026, 1, 1, 14, 0, tzinfo=UTC)
_HOUR = timedelta(hours=1)
_MINUTE = timedelta(minutes=1)


def _sample_config(*, claude_enabled: bool = False) -> PrimerConfig:
    return PrimerConfig(
        poll_minutes=5,
        start=_NOW - 6 * _HOUR,
        targets={
            "claude": TargetConfig(
                enabled=claude_enabled,
                binary_path="/opt/fake/bin/claude" if claude_enabled else None,
                model=DEFAULT_MODELS["claude"],
                prompt=DEFAULT_PROMPT,
                weekly_floor=0.0,
            ),
            "agy_gemini": TargetConfig(
                enabled=True,
                binary_path="/opt/fake/bin/agy",
                model=DEFAULT_MODELS["agy_gemini"],
                prompt=DEFAULT_PROMPT,
                weekly_floor=0.20,
            ),
            "agy_3p": TargetConfig(
                enabled=True,
                binary_path="/opt/fake/bin/agy",
                model=DEFAULT_MODELS["agy_3p"],
                prompt=DEFAULT_PROMPT,
                weekly_floor=0.20,
            ),
        },
    )


class FormatLogLineTest(unittest.TestCase):
    """Multi-target log-line formatting and detail sanitization."""

    def test_emits_utc_target_outcome_window_and_detail(self) -> None:
        ends = _NOW + 5 * _HOUR
        line = format_log_line(_NOW, "agy_gemini", "ok", ends, "ping succeeded")
        self.assertEqual(
            line,
            "2026-01-01T14:00:00+00:00 agy_gemini ok "
            "window_ends_at=2026-01-01T19:00:00+00:00 ping succeeded",
        )

    def test_emits_none_when_window_ends_at_is_absent(self) -> None:
        line = format_log_line(_NOW, "agy_3p", "failed", None, "exit 1: timeout")
        self.assertEqual(
            line,
            "2026-01-01T14:00:00+00:00 agy_3p failed window_ends_at=none exit 1: timeout",
        )

    def test_sanitizes_control_characters_and_caps_detail(self) -> None:
        raw = "line1\n\x1b[31m\tline2 " + ("x" * (LOG_DETAIL_MAX_CHARS + 50))
        line = format_log_line(_NOW, "claude", "failed", None, raw)
        self.assertNotIn("\n", line)
        self.assertNotIn("\x1b", line)
        parsed = parse_log_line(line)
        self.assertEqual(len(parsed.detail), LOG_DETAIL_MAX_CHARS)
        self.assertTrue(parsed.detail.startswith("line1 [31m line2 "))

    def test_empty_detail_omits_trailing_space(self) -> None:
        line = format_log_line(_NOW, "agy_gemini", "ok", None, "   \n  ")
        self.assertEqual(
            line, "2026-01-01T14:00:00+00:00 agy_gemini ok window_ends_at=none"
        )


class ParseLogLineTest(unittest.TestCase):
    """Parsing both multi-target lines and legacy single-target lines."""

    def test_parses_multi_target_lines_and_round_trips(self) -> None:
        ends = _NOW + 5 * _HOUR
        for target_id in TARGET_IDS:
            with self.subTest(target_id=target_id):
                line = format_log_line(_NOW, target_id, "ok", ends, "ping succeeded")
                parsed = parse_log_line(line)
                self.assertEqual(
                    parsed,
                    ParsedLogLine(
                        when="2026-01-01T14:00:00+00:00",
                        target_id=target_id,
                        outcome="ok",
                        window_ends_at="2026-01-01T19:00:00+00:00",
                        detail="ping succeeded",
                    ),
                )

    def test_parses_multi_target_without_window_field_or_detail(self) -> None:
        no_window = parse_log_line(
            "2026-01-01T14:00:00+00:00 agy_gemini error unexpected_shape"
        )
        self.assertEqual(
            no_window,
            ParsedLogLine(
                when="2026-01-01T14:00:00+00:00",
                target_id="agy_gemini",
                outcome="error",
                window_ends_at=None,
                detail="unexpected_shape",
            ),
        )
        no_detail = parse_log_line(
            "2026-01-01T14:00:00+00:00 agy_3p ok window_ends_at=none"
        )
        self.assertEqual(no_detail.detail, "")
        self.assertIsNone(no_detail.window_ends_at)
        two_tokens = parse_log_line("2026-01-01T14:00:00+00:00 agy_gemini")
        self.assertEqual(two_tokens.target_id, "agy_gemini")
        self.assertEqual(two_tokens.outcome, "error")
        three_tokens = parse_log_line("2026-01-01T14:00:00+00:00 agy_gemini ok")
        self.assertEqual(three_tokens.target_id, "agy_gemini")
        self.assertEqual(three_tokens.outcome, "ok")
        self.assertIsNone(three_tokens.window_ends_at)
        self.assertEqual(three_tokens.detail, "")

    def test_parses_legacy_single_target_lines_as_claude(self) -> None:
        legacy_full = parse_log_line(
            "2026-01-01T10:00:00+00:00 ok "
            "window_ends_at=2026-01-01T15:00:00+00:00 ping succeeded"
        )
        self.assertEqual(
            legacy_full,
            ParsedLogLine(
                when="2026-01-01T10:00:00+00:00",
                target_id="claude",
                outcome="ok",
                window_ends_at="2026-01-01T15:00:00+00:00",
                detail="ping succeeded",
            ),
        )
        legacy_no_window = parse_log_line(
            "2026-01-01T12:30:00+00:00 error no_window_field_detail"
        )
        self.assertEqual(legacy_no_window.target_id, "claude")
        self.assertEqual(legacy_no_window.outcome, "error")
        self.assertEqual(legacy_no_window.detail, "no_window_field_detail")
        legacy_no_detail = parse_log_line(
            "2026-01-01T13:30:00+00:00 custom_status window_ends_at=none"
        )
        self.assertEqual(legacy_no_detail.target_id, "claude")
        self.assertEqual(legacy_no_detail.outcome, "custom_status")
        self.assertEqual(legacy_no_detail.detail, "")

    def test_parses_malformed_lines_without_raising(self) -> None:
        malformed = parse_log_line("malformed_single_token")
        self.assertEqual(
            malformed,
            ParsedLogLine(
                when="",
                target_id="claude",
                outcome="error",
                window_ends_at=None,
                detail="malformed_single_token",
            ),
        )
        blank = parse_log_line("   ")
        self.assertEqual(blank.when, "")
        self.assertEqual(blank.target_id, "claude")
        self.assertEqual(blank.outcome, "error")


class FormatStatusTest(unittest.TestCase):
    """Multi-target status formatting for CLI `--mode status`."""

    def test_formats_enabled_agy_targets_and_disabled_claude(self) -> None:
        ends = _NOW + 3 * _HOUR
        weekly_reset = _NOW + timedelta(days=3)
        state = PrimerState(
            targets={
                "claude": EMPTY_TARGET_STATE,
                "agy_gemini": TargetState(
                    window_ends_at=ends,
                    window_end_source="server",
                    last_ping_at=_NOW - 2 * _HOUR,
                    last_attempt_at=_NOW - 2 * _HOUR,
                    last_outcome="ok",
                    consecutive_failures=0,
                    signed_out_since=None,
                    five_hour_remaining=0.80,
                    weekly_remaining=0.65,
                    weekly_resets_at=weekly_reset,
                ),
                "agy_3p": TargetState(
                    window_ends_at=None,
                    window_end_source=None,
                    last_ping_at=None,
                    last_attempt_at=_NOW - 5 * _MINUTE,
                    last_outcome=OUTCOME_WEEKLY_GUARDED,
                    consecutive_failures=0,
                    signed_out_since=None,
                    five_hour_remaining=1.0,
                    weekly_remaining=0.15,
                    weekly_resets_at=None,
                ),
            }
        )
        text = format_status(
            _sample_config(claude_enabled=False),
            state,
            now=_NOW,
            state_dir=Path("/opt/fake/state"),
            job=("launchd agent", "loaded"),
        )
        self.assertIn("[Claude]", text)
        self.assertIn("disabled", text)
        self.assertIn("[Gemini]", text)
        self.assertIn("80%", text)
        self.assertIn("65%", text)
        self.assertIn(format_local(weekly_reset), text)
        self.assertIn("[Antigravity other models]", text)
        self.assertIn("guarded (weekly floor reached)", text)
        self.assertIn("scheduler (launchd agent)", text)
        self.assertIn("loaded", text)
        self.assertIn(str(Path("/opt/fake/state")), text)

    def test_formats_failing_signed_out_legacy_attempts_and_missing_config(
        self,
    ) -> None:
        state = PrimerState(
            targets={
                "claude": TargetState(
                    window_ends_at=_NOW - 10 * _MINUTE,
                    window_end_source="server",
                    last_ping_at=_NOW - 6 * _HOUR,
                    last_attempt_at=None,
                    last_outcome="failed",
                    consecutive_failures=12,
                    signed_out_since=None,
                ),
                "agy_gemini": TargetState(
                    window_ends_at=None,
                    window_end_source=None,
                    last_ping_at=_NOW - 2 * _HOUR,
                    last_attempt_at=None,
                    last_outcome="ok",
                    consecutive_failures=0,
                    signed_out_since=None,
                ),
                "agy_3p": TargetState(
                    window_ends_at=None,
                    window_end_source=None,
                    last_ping_at=None,
                    last_attempt_at=_NOW - 5 * _MINUTE,
                    last_outcome="signed_out",
                    consecutive_failures=0,
                    signed_out_since=_NOW - _HOUR,
                ),
            }
        )
        text = format_status(None, state, now=_NOW, state_dir=Path("/opt/fake/state"))
        self.assertIn("not installed", text)
        self.assertIn("unknown (failed)", text)
        self.assertIn("failing (12 pings in a row)", text)
        self.assertIn("at the next tick", text)
        self.assertIn(f"{format_local(_NOW - 2 * _HOUR)} (ok)", text)
        self.assertIn(f"paused (signed out since {format_local(_NOW - _HOUR)})", text)

    def test_empty_state_reports_never_and_ok(self) -> None:
        text = format_status(
            _sample_config(claude_enabled=True),
            EMPTY_STATE,
            now=_NOW,
            state_dir=Path("/opt/fake/state"),
        )
        self.assertIn("never (none)", text)
        self.assertIn("unknown (none)", text)
        self.assertIn("ok", text)


if __name__ == "__main__":
    unittest.main()
