"""Tests for multi-target `status_html` rendering and atomic private writes."""

from __future__ import annotations

import os
import re
import stat
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT / "src"))

from state_store import (  # noqa: E402 - import follows the sys.path bootstrap above
    DEFAULT_MODELS,
    DEFAULT_PROMPT,
    EMPTY_STATE,
    EMPTY_TARGET_STATE,
    LOG_FILENAME,
    PrimerConfig,
    PrimerState,
    TargetConfig,
    TargetState,
)
from status_html import (  # noqa: E402 - same bootstrap
    MAX_LOG_ROWS,
    PREVIEW_LOG_ROWS,
    STATUS_HTML_FILENAME,
    render_status_html,
    write_status_html,
)
from window_rules import OUTCOME_WEEKLY_GUARDED  # noqa: E402 - same bootstrap

_FIXED_NOW = datetime(2026, 1, 1, 14, 0, tzinfo=UTC)
_PRIVATE_DIR_MODE = 0o700
_FAKE_AGY = "/opt/fake/bin/agy"
_FAKE_CLAUDE = "/opt/fake/bin/claude"


def _make_config(
    *,
    claude_enabled: bool = False,
    agy_gemini_enabled: bool = True,
    agy_3p_enabled: bool = True,
    start: datetime | None = datetime(2026, 1, 1, 6, 0, tzinfo=UTC),
) -> PrimerConfig:
    return PrimerConfig(
        poll_minutes=5,
        start=start,
        targets={
            "claude": TargetConfig(
                claude_enabled,
                _FAKE_CLAUDE if claude_enabled else None,
                DEFAULT_MODELS["claude"],
                DEFAULT_PROMPT,
                0.0,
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
    five_hour: float | None = None,
    weekly: float | None = None,
    weekly_reset: datetime | None = None,
) -> TargetState:
    return TargetState(
        ends,
        source,
        last_ping,
        last_attempt,
        outcome,
        failures,
        signed_out,
        five_hour,
        weekly,
        weekly_reset,
    )


def _state_with(**overrides: TargetState) -> PrimerState:
    targets = {
        "claude": EMPTY_TARGET_STATE,
        "agy_gemini": EMPTY_TARGET_STATE,
        "agy_3p": EMPTY_TARGET_STATE,
    }
    targets.update(overrides)
    return PrimerState(targets=targets)


def _render(
    config: PrimerConfig | None,
    state: PrimerState,
    lines: list[str] | None = None,
    *,
    label: str = "~/.usage_window_primer",
    agent_enabled: bool | None = None,
) -> str:
    return render_status_html(
        config,
        state,
        lines or [],
        now=_FIXED_NOW,
        state_dir_label=label,
        agent_enabled=agent_enabled,
    )


class RenderStatusHtmlTest(unittest.TestCase):
    """Pure HTML rendering: CSP, 3 tabs, target grid, quota, log tables, config tab."""

    def test_csp_style_hash_and_zero_script_or_inline_style(self) -> None:
        state = _state_with(
            agy_gemini=_tstate(
                ends=_FIXED_NOW + timedelta(hours=3),
                source="server",
                last_ping=_FIXED_NOW - timedelta(hours=2),
                last_attempt=_FIXED_NOW - timedelta(hours=2),
                outcome="ok",
                five_hour=0.80,
                weekly=0.70,
                weekly_reset=_FIXED_NOW + timedelta(days=4),
            )
        )
        html = _render(_make_config(), state)
        self.assertTrue(html.startswith("<!doctype html>\n"))
        self.assertRegex(
            html,
            r'http-equiv="Content-Security-Policy" '
            r"content=\"default-src 'none'; style-src 'sha256-[A-Za-z0-9+/=]+'; "
            r"base-uri 'none'; form-action 'none'\"",
        )
        self.assertNotIn("<script", html.lower())
        self.assertNotIn("style=", html.lower())
        self.assertIn('<svg class="mark"', html)
        self.assertIn('<svg class="bar"', html)
        self.assertIn('id="t-overview" class="tab-input" checked>', html)
        self.assertIn('id="t-log" class="tab-input">', html)
        self.assertIn('id="t-config" class="tab-input">', html)
        self.assertIn('id="p-overview"', html)
        self.assertIn('id="p-log"', html)
        self.assertIn('id="p-config"', html)

    def test_overview_renders_target_grid_with_agy_quotas_and_disabled_claude(
        self,
    ) -> None:
        weekly_reset = _FIXED_NOW + timedelta(days=3)
        state = _state_with(
            agy_gemini=_tstate(
                ends=_FIXED_NOW + timedelta(hours=4),
                source="server",
                last_ping=_FIXED_NOW - timedelta(hours=1),
                last_attempt=_FIXED_NOW - timedelta(hours=1),
                outcome="ok",
                five_hour=0.82,
                weekly=0.64,
                weekly_reset=weekly_reset,
            ),
            agy_3p=_tstate(
                ends=_FIXED_NOW - timedelta(minutes=10),
                source="server",
                last_ping=_FIXED_NOW - timedelta(hours=5, minutes=10),
                last_attempt=_FIXED_NOW - timedelta(minutes=5),
                outcome=OUTCOME_WEEKLY_GUARDED,
                five_hour=1.0,
                weekly=0.18,
            ),
        )
        html = _render(_make_config(claude_enabled=False), state)
        overview = html.split('id="p-overview"', 1)[1].split("</section>", 1)[0]
        self.assertIn('class="target-grid"', overview)
        self.assertIn("Gemini", overview)
        self.assertIn("Antigravity other models", overview)
        self.assertIn("Claude", overview)
        self.assertIn('class="card target-card off"', overview)
        self.assertIn('<span class="st off">Off</span>', overview)
        self.assertIn("82%", overview)
        self.assertIn("64%", overview)
        self.assertIn("2026-01-04T14:00:00+00:00", overview)
        self.assertIn("18%", overview)
        self.assertIn("Guarded", overview)
        self.assertIn('width="20"', overview)
        self.assertIn("1 h ago", overview)

    def test_every_primer_state_headline_and_chip(self) -> None:
        cfg = _make_config(claude_enabled=True)
        cases: list[tuple[str, PrimerState, bool | None, str, str]] = [
            (
                "agent off overrides failing",
                _state_with(agy_gemini=_tstate(outcome="failed", failures=15)),
                False,
                "Primer agent is switched off",
                "st off",
            ),
            (
                "signed out",
                _state_with(
                    claude=_tstate(outcome="signed_out", signed_out=_FIXED_NOW)
                ),
                True,
                "Paused (signed out)",
                "st warn",
            ),
            (
                "weekly guarded",
                _state_with(
                    agy_gemini=_tstate(
                        outcome=OUTCOME_WEEKLY_GUARDED, five_hour=1.0, weekly=0.15
                    )
                ),
                True,
                "Guarded",
                "st warn",
            ),
            (
                "weekly guarded overrides prior failures",
                _state_with(
                    agy_gemini=_tstate(
                        outcome=OUTCOME_WEEKLY_GUARDED, failures=12, weekly=0.15
                    )
                ),
                True,
                "Guarded",
                "st warn",
            ),
            (
                "failing streak",
                _state_with(agy_3p=_tstate(outcome="failed", failures=12)),
                None,
                "Failing",
                "st bad",
            ),
            (
                "transient failures",
                _state_with(agy_3p=_tstate(outcome="failed", failures=3)),
                True,
                "Degraded",
                "st warn",
            ),
            (
                "window open",
                _state_with(
                    agy_gemini=_tstate(
                        ends=_FIXED_NOW + timedelta(hours=2, minutes=30),
                        source="server",
                        last_ping=_FIXED_NOW - timedelta(hours=2, minutes=30),
                        last_attempt=_FIXED_NOW - timedelta(hours=2, minutes=30),
                        outcome="ok",
                    )
                ),
                True,
                "Open",
                'class="st"',
            ),
            ("waiting empty state", EMPTY_STATE, None, "Waiting", 'class="st"'),
        ]
        for label, state, enabled, chip_text, chip_marker in cases:
            with self.subTest(case=label):
                html = _render(cfg, state, agent_enabled=enabled)
                self.assertIn(chip_text, html)
                self.assertIn(chip_marker, html)

    def test_all_targets_disabled_renders_all_off_cards(self) -> None:
        cfg = _make_config(
            claude_enabled=False, agy_gemini_enabled=False, agy_3p_enabled=False
        )
        html = _render(cfg, EMPTY_STATE)
        self.assertEqual(html.count('class="card target-card off"'), 3)
        self.assertIn("All targets disabled", html)

    def test_recent_pings_shows_newest_10_with_target_column(self) -> None:
        self.assertEqual(PREVIEW_LOG_ROWS, 10)
        lines = [
            f"2026-01-01T00:{i:02d}:00+00:00 agy_gemini ok window_ends_at=none entry-{i}"
            for i in range(15)
        ]
        html = _render(_make_config(), EMPTY_STATE, lines)
        overview = html.split('id="p-overview"', 1)[1].split("</section>", 1)[0]
        self.assertIn("<th>Target</th>", overview)
        self.assertIn("Gemini", overview)
        self.assertEqual(len(re.findall(r"<tr><td\b", overview)), 10)
        self.assertIn("entry-14", overview)
        self.assertIn("entry-5", overview)
        self.assertNotIn("entry-4<", overview)

    def test_ping_log_parsing_targets_pills_and_cap(self) -> None:
        empty_html = _render(_make_config(), EMPTY_STATE, ["", "   "])
        self.assertIn("No pings recorded yet.", empty_html)

        lines = [
            "2026-01-01T10:00:00+00:00 ok window_ends_at=2026-01-01T15:00:00+00:00 legacy ok",
            "2026-01-01T11:00:00+00:00 agy_gemini limited window_ends_at=2026-01-01T16:00:00+00:00 at limit",
            "2026-01-01T12:00:00+00:00 agy_3p failed window_ends_at=none exit 1: timeout",
            "2026-01-01T12:30:00+00:00 agy_3p weekly_guarded window_ends_at=none weekly 15% <= 20%",
            "2026-01-01T13:00:00+00:00 claude signed_out window_ends_at=none please sign in",
            "2026-01-01T13:30:00+00:00 custom_status window_ends_at=none",
            "malformed_single_token",
        ]
        html = _render(_make_config(), EMPTY_STATE, lines)
        log_panel = html.split('id="p-log"', 1)[1].split("</section>", 1)[0]
        self.assertIn("<th>Time (UTC)</th>", log_panel)
        self.assertIn("<th>Target</th>", log_panel)
        self.assertIn("<th>Outcome</th>", log_panel)
        self.assertIn("<th>Detail</th>", log_panel)
        self.assertLess(
            log_panel.index("malformed_single_token"), log_panel.index("legacy ok")
        )
        self.assertIn("Claude", log_panel)
        self.assertIn("Gemini", log_panel)
        self.assertIn("Antigravity other models", log_panel)
        self.assertIn('<span class="st">ok</span>', log_panel)
        self.assertIn('<span class="st">limited</span>', log_panel)
        self.assertIn('<span class="st bad">error</span>', log_panel)
        self.assertIn('<span class="st warn">weekly_guarded</span>', log_panel)
        self.assertIn('<span class="st warn">signed_out</span>', log_panel)
        self.assertIn('<span class="st off">custom_status</span>', log_panel)

        many_lines = [
            f"2026-01-01T00:{i:02d}:00+00:00 agy_gemini ok window_ends_at=none entry-{i}"
            for i in range(MAX_LOG_ROWS + 10)
        ]
        capped_html = _render(_make_config(), EMPTY_STATE, many_lines)
        self.assertIn(f"entry-{MAX_LOG_ROWS + 9}", capped_html)
        self.assertNotIn("entry-0<", capped_html)
        self.assertIn(
            f"Showing newest {MAX_LOG_ROWS} of {MAX_LOG_ROWS + 10} log entries.",
            capped_html,
        )
        capped_panel = capped_html.split('id="p-log"', 1)[1].split("</section>", 1)[0]
        self.assertEqual(len(re.findall(r"<tr><td\b", capped_panel)), MAX_LOG_ROWS)

    def test_config_tab_renders_global_settings_and_per_target_table(self) -> None:
        html = _render(_make_config(claude_enabled=False), EMPTY_STATE)
        config_panel = html.split('id="p-config"', 1)[1].split("</section>", 1)[0]
        self.assertIn("poll_minutes", config_panel)
        self.assertIn("5", config_panel)
        self.assertIn("start", config_panel)
        self.assertIn("state_dir", config_panel)
        self.assertIn("~/.usage_window_primer", config_panel)
        for header in (
            "Target",
            "Send pings",
            "Show usage",
            "Model",
            "Weekly floor",
            "Binary",
        ):
            self.assertIn(f"<th>{header}</th>", config_panel)
        self.assertIn("Claude", config_panel)
        self.assertIn("Gemini", config_panel)
        self.assertIn("Antigravity other models", config_panel)
        self.assertIn(DEFAULT_MODELS["agy_gemini"], config_panel)
        self.assertIn(DEFAULT_MODELS["agy_3p"], config_panel)
        self.assertIn("20%", config_panel)
        self.assertIn(_FAKE_AGY, config_panel)

    def test_config_none_shows_empty_message_and_target_cards_still_render(
        self,
    ) -> None:
        html = _render(None, EMPTY_STATE, label="state")
        self.assertIn("at next tick", html)
        self.assertIn("never", html)
        self.assertIn("No configuration recorded yet.", html)
        self.assertIn("Claude", html)
        self.assertIn("Gemini", html)
        self.assertIn("Antigravity other models", html)

    def test_untrusted_values_are_html_escaped(self) -> None:
        xss = '<script>alert("x")</script>&\''
        evil_config = PrimerConfig(
            poll_minutes=5,
            start=None,
            targets={
                "claude": TargetConfig(True, xss, xss, xss, 0.0),
                "agy_gemini": TargetConfig(False, None, xss, xss, 0.0),
                "agy_3p": TargetConfig(False, None, xss, xss, 0.0),
            },
        )
        html = render_status_html(
            evil_config,
            EMPTY_STATE,
            [f"2026-01-01T10:00:00+00:00 claude failed window_ends_at=none {xss}"],
            now=_FIXED_NOW,
            state_dir_label=xss,
        )
        self.assertNotIn("<script>", html)
        self.assertIn(
            "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;&amp;&#x27;", html
        )

    def test_progress_bar_ended_window_renders_zero_width(self) -> None:
        state = _state_with(
            agy_gemini=_tstate(
                ends=_FIXED_NOW - timedelta(minutes=15),
                source="server",
                last_ping=_FIXED_NOW - timedelta(hours=5, minutes=15),
                last_attempt=_FIXED_NOW - timedelta(hours=5, minutes=15),
                outcome="ok",
            )
        )
        html = _render(_make_config(), state)
        self.assertIn("Window ended", html)
        self.assertIn('width="0"', html)

    def test_log_tab_attention_ignores_disabled_targets_and_agent_off(self) -> None:
        state = _state_with(
            claude=_tstate(
                ends=_FIXED_NOW + timedelta(hours=2),
                source="server",
                last_ping=_FIXED_NOW - timedelta(hours=3),
                last_attempt=_FIXED_NOW - timedelta(hours=3),
                outcome="ok",
            ),
            agy_gemini=_tstate(outcome="failed", failures=15),
        )
        # Disabled target failures and agent-off both keep the Ping Log badge neutral.
        for html in (
            _render(_make_config(agy_gemini_enabled=False), state),
            _render(_make_config(agy_gemini_enabled=True), state, agent_enabled=False),
        ):
            log_label = html.split('" for="t-log">', 1)[1].split("</label>", 1)[0]
            self.assertNotIn("attn", log_label)


class WriteStatusHtmlTest(unittest.TestCase):
    """Atomic 0600 file writes, log reading, and state_dir display labels."""

    def test_writes_atomically_at_mode_0600_and_reads_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            state_dir.mkdir(mode=_PRIVATE_DIR_MODE)
            (state_dir / LOG_FILENAME).write_text(
                "2026-01-01T12:00:00+00:00 agy_gemini ok window_ends_at=none logged-ok\n",
                encoding="utf-8",
                newline="\n",
            )
            written = write_status_html(
                state_dir, _make_config(), EMPTY_STATE, now=_FIXED_NOW
            )
            self.assertEqual(written, state_dir / STATUS_HTML_FILENAME)
            self.assertTrue(written.is_file())
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(written.stat().st_mode), 0o600)
            text = written.read_text(encoding="utf-8")
            self.assertIn("logged-ok", text)
            self.assertIn("Gemini", text)

    def test_ignores_missing_log_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            written = write_status_html(state_dir, None, EMPTY_STATE, now=_FIXED_NOW)
            self.assertTrue(written.is_file())
            self.assertIn("No pings recorded yet.", written.read_text(encoding="utf-8"))

    def test_state_dir_display_label_inside_and_outside_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = (Path(tmp) / "home").resolve()
            cases = (
                (fake_home / ".usage_window_primer", "~/.usage_window_primer"),
                (fake_home, ">~<"),
                ((Path(tmp) / "other_state").resolve(), ">other_state<"),
            )
            with mock.patch("status_html.Path.home", return_value=fake_home):
                for target_dir, expected in cases:
                    out = write_status_html(
                        target_dir, _make_config(), EMPTY_STATE, now=_FIXED_NOW
                    )
                    self.assertIn(expected, out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
