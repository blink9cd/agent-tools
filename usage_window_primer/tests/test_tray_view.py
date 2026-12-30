"""Tests for `tray_view` (`tray.json` builder/writer) and its status/tick hooks."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT / "src"))

from failure_alert import ALERT_AFTER_FAILURES  # noqa: E402 - import follows bootstrap
from state_store import (  # noqa: E402 - same bootstrap
    DEFAULT_MODELS,
    DEFAULT_PROMPT,
    EMPTY_STATE,
    EMPTY_TARGET_STATE,
    PrimerConfig,
    PrimerState,
    TargetConfig,
    TargetState,
    to_utc_iso,
)
from status_html import write_status_html  # noqa: E402 - same bootstrap
from tick_runner import TickContext, run_targets_tick  # noqa: E402 - same bootstrap
from tray_view import (  # noqa: E402 - same bootstrap
    TRAY_JSON_FILENAME,
    build_tray_document,
    write_tray_json,
)
from usage_record import (  # noqa: E402 - same bootstrap
    KIND_FIVE_HOUR,
    KIND_WEEKLY,
    KIND_WEEKLY_SCOPED,
    STATUS_SIGNED_OUT,
    UsageLimit,
    UsageRecord,
    failed_read,
    successful_read,
)
from window_rules import OUTCOME_WEEKLY_GUARDED  # noqa: E402 - same bootstrap

_FIXED_NOW = datetime(2026, 6, 15, 14, 0, tzinfo=UTC)
_FAKE_AGY = "/opt/fake/bin/agy"
_FAKE_CLAUDE = "/opt/fake/bin/claude"


def _make_config(
    *,
    claude_enabled: bool = False,
    claude_show_usage: bool = False,
    agy_gemini_enabled: bool = True,
    agy_3p_enabled: bool = True,
) -> PrimerConfig:
    return PrimerConfig(
        poll_minutes=5,
        start=datetime(2026, 6, 15, 6, 0, tzinfo=UTC),
        targets={
            "claude": TargetConfig(
                claude_enabled,
                _FAKE_CLAUDE if claude_enabled else None,
                DEFAULT_MODELS["claude"],
                DEFAULT_PROMPT,
                0.0,
                show_usage=claude_show_usage,
            ),
            "agy_gemini": TargetConfig(
                agy_gemini_enabled,
                _FAKE_AGY if agy_gemini_enabled else None,
                DEFAULT_MODELS["agy_gemini"],
                DEFAULT_PROMPT,
                0.20,
            ),
            "agy_3p": TargetConfig(
                agy_3p_enabled,
                _FAKE_AGY if agy_3p_enabled else None,
                DEFAULT_MODELS["agy_3p"],
                DEFAULT_PROMPT,
                0.20,
            ),
        },
    )


def _tstate(
    *,
    ends: datetime | None = None,
    source: str | None = None,
    last_ping: datetime | None = None,
    last_attempt: datetime | None = _FIXED_NOW,
    outcome: str | None = None,
    failures: int = 0,
    signed_out: datetime | None = None,
    usage: UsageRecord | None = None,
) -> TargetState:
    return TargetState(
        ends,
        source,
        last_ping,
        last_attempt,
        outcome,
        failures,
        signed_out,
        None,
        None,
        None,
        usage=usage,
    )


def _state_with(**overrides: TargetState) -> PrimerState:
    targets = {
        "claude": EMPTY_TARGET_STATE,
        "agy_gemini": EMPTY_TARGET_STATE,
        "agy_3p": EMPTY_TARGET_STATE,
    }
    targets.update(overrides)
    return PrimerState(targets=targets)


class BuildTrayDocumentTest(unittest.TestCase):
    """Pure `tray.json` document builder behavior."""

    def test_healthy_targets_emit_uncounted_info_rows_with_limits_and_reset(
        self,
    ) -> None:
        config = _make_config(claude_enabled=True)
        claude_ends = _FIXED_NOW + timedelta(hours=3)
        gemini_ends = _FIXED_NOW + timedelta(hours=2)
        claude_usage = successful_read(
            (
                UsageLimit(KIND_FIVE_HOUR, "5-hour", 0.854, claude_ends),
                UsageLimit(KIND_WEEKLY, "Weekly", 0.491, None),
                UsageLimit(KIND_WEEKLY_SCOPED, "Weekly Fable", 0.70, None),
            ),
            now=_FIXED_NOW,
            display_name=None,
        )
        state = _state_with(
            claude=_tstate(
                ends=claude_ends,
                source="server",
                last_ping=_FIXED_NOW - timedelta(hours=2),
                outcome="ok",
                usage=claude_usage,
            ),
            agy_gemini=_tstate(
                ends=gemini_ends,
                source="server",
                last_ping=_FIXED_NOW - timedelta(hours=3),
                outcome="ok",
            ),
        )
        doc = build_tray_document(config, state, now=_FIXED_NOW)
        claude_local = claude_ends.astimezone().strftime("%H:%M")
        gemini_local = gemini_ends.astimezone().strftime("%H:%M")
        self.assertEqual(
            doc,
            {
                "format": 1,
                "built": to_utc_iso(_FIXED_NOW),
                "attention": [
                    {
                        "severity": "info",
                        "text": (
                            "Claude: 5-hour 85%, Weekly 49%, Weekly Fable 70%"
                            f" (resets {claude_local})"
                        ),
                    },
                    {
                        "severity": "info",
                        "text": f"Gemini: Usage window is open (resets {gemini_local})",
                    },
                    {
                        "severity": "info",
                        "text": "Antigravity other models: Waiting for next poll slot",
                    },
                ],
            },
        )

    def test_usage_only_and_disabled_targets(self) -> None:
        config = _make_config(
            claude_enabled=False,
            claude_show_usage=True,
            agy_gemini_enabled=False,
            agy_3p_enabled=False,
        )
        limits = (UsageLimit(KIND_FIVE_HOUR, "5-hour", 0.90, None),)
        state = _state_with(
            claude=_tstate(
                usage=successful_read(limits, now=_FIXED_NOW, display_name=None)
            )
        )
        doc = build_tray_document(config, state, now=_FIXED_NOW)
        self.assertEqual(
            doc["attention"],
            [{"severity": "info", "text": "Claude: 5-hour 90%"}],
        )

        # Usage-only with no limits yet falls back to summary.headline ("Showing usage").
        doc_no_limits = build_tray_document(config, EMPTY_STATE, now=_FIXED_NOW)
        self.assertEqual(
            doc_no_limits["attention"],
            [{"severity": "info", "text": "Claude: Showing usage"}],
        )

        # Usage-only warning maps to attention.
        signed_out = failed_read(None, STATUS_SIGNED_OUT, now=_FIXED_NOW)
        doc_warn = build_tray_document(
            config, _state_with(claude=_tstate(usage=signed_out)), now=_FIXED_NOW
        )
        self.assertEqual(
            doc_warn["attention"],
            [{"severity": "attention", "text": "Claude: Signed out"}],
        )

        # All targets disabled produces no rows.
        all_off = _make_config(
            claude_enabled=False, agy_gemini_enabled=False, agy_3p_enabled=False
        )
        self.assertEqual(
            build_tray_document(all_off, EMPTY_STATE, now=_FIXED_NOW)["attention"], []
        )

    def test_failing_and_warning_targets_map_to_failed_and_attention(self) -> None:
        config = _make_config(claude_enabled=True)
        third_party_usage = successful_read(
            (), now=_FIXED_NOW, display_name="Third-Party Models"
        )
        state = _state_with(
            claude=_tstate(outcome="failed", failures=ALERT_AFTER_FAILURES),
            agy_gemini=_tstate(outcome="signed_out", signed_out=_FIXED_NOW),
            agy_3p=_tstate(outcome=OUTCOME_WEEKLY_GUARDED, usage=third_party_usage),
        )
        doc = build_tray_document(config, state, now=_FIXED_NOW)
        self.assertEqual(doc["format"], 1)
        self.assertEqual(doc["built"], to_utc_iso(_FIXED_NOW))
        self.assertEqual(
            doc["attention"],
            [
                {"severity": "failed", "text": "Claude: Primer is failing"},
                {"severity": "attention", "text": "Gemini: Paused (signed out)"},
                {
                    "severity": "attention",
                    "text": "Third-Party Models: Weekly quota floor reached",
                },
            ],
        )

    def test_missing_config_emits_unknown_row(self) -> None:
        doc = build_tray_document(None, EMPTY_STATE, now=_FIXED_NOW)
        self.assertEqual(
            doc["attention"],
            [{"severity": "unknown", "text": "Config file is missing."}],
        )

    def test_agent_disabled_emits_info_row_and_no_target_rows(self) -> None:
        config = _make_config(claude_enabled=True)
        state = _state_with(claude=_tstate(outcome="failed", failures=5))
        doc = build_tray_document(config, state, now=_FIXED_NOW, agent_enabled=False)
        self.assertEqual(
            doc["attention"],
            [{"severity": "info", "text": "Primer agent is switched off."}],
        )

    def test_missing_config_and_agent_disabled_emits_both_rows(self) -> None:
        doc = build_tray_document(
            None, EMPTY_STATE, now=_FIXED_NOW, agent_enabled=False
        )
        self.assertEqual(
            doc["attention"],
            [
                {"severity": "info", "text": "Primer agent is switched off."},
                {"severity": "unknown", "text": "Config file is missing."},
            ],
        )


class WriteTrayJsonAndHooksTest(unittest.TestCase):
    """Atomic file writer and integration with `status_html` and `tick_runner`."""

    def test_write_tray_json_writes_formatted_json_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            state_dir = Path(raw)
            config = _make_config()
            written_path = write_tray_json(
                state_dir, config, EMPTY_STATE, now=_FIXED_NOW
            )
            self.assertEqual(written_path, state_dir / TRAY_JSON_FILENAME)
            text = written_path.read_text(encoding="utf-8")
            self.assertTrue(text.endswith("\n"))
            self.assertEqual(
                json.loads(text),
                build_tray_document(config, EMPTY_STATE, now=_FIXED_NOW),
            )

    def test_write_status_html_also_writes_tray_json(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            state_dir = Path(raw)
            config = _make_config(claude_enabled=True)
            state = _state_with(
                claude=_tstate(outcome="failed", failures=ALERT_AFTER_FAILURES)
            )
            write_status_html(state_dir, config, state, now=_FIXED_NOW)
            tray_path = state_dir / TRAY_JSON_FILENAME
            self.assertTrue(tray_path.is_file())
            payload = json.loads(tray_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["built"], to_utc_iso(_FIXED_NOW))
            self.assertEqual(
                payload["attention"],
                [
                    {"severity": "failed", "text": "Claude: Primer is failing"},
                    {
                        "severity": "info",
                        "text": "Gemini: Waiting for next poll slot",
                    },
                    {
                        "severity": "info",
                        "text": "Antigravity other models: Waiting for next poll slot",
                    },
                ],
            )

    def test_quiet_healthy_tick_refreshes_tray_json_built_timestamp(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            state_dir = Path(raw)
            config = _make_config(
                claude_enabled=True, agy_gemini_enabled=False, agy_3p_enabled=False
            )
            open_claude = _tstate(
                ends=_FIXED_NOW + timedelta(hours=3),
                source="server",
                last_ping=_FIXED_NOW - timedelta(hours=2),
                last_attempt=_FIXED_NOW - timedelta(minutes=5),
                outcome="ok",
            )
            state = _state_with(claude=open_claude)

            def _unexpected_runner(*_args: object, **_kwargs: object) -> object:
                raise AssertionError("quiet tick must not invoke any subprocess")

            ctx = TickContext(
                state_dir=state_dir,
                now=_FIXED_NOW,
                run=_unexpected_runner,  # type: ignore[arg-type]
                environ={},
                platform="win32",
                err=io.StringIO(),
            )
            failed = run_targets_tick(config, state, ("claude",), ctx)
            self.assertFalse(failed)
            tray_path = state_dir / TRAY_JSON_FILENAME
            self.assertTrue(tray_path.is_file())
            payload = json.loads(tray_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["built"], to_utc_iso(_FIXED_NOW))
            expected_end = (
                (_FIXED_NOW + timedelta(hours=3)).astimezone().strftime("%H:%M")
            )
            self.assertEqual(
                payload["attention"],
                [
                    {
                        "severity": "info",
                        "text": f"Claude: Usage window is open (resets {expected_end})",
                    }
                ],
            )


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()
