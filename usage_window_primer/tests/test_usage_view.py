"""Usage as `--mode status` and `status.html` show it, with pings on or off."""

from __future__ import annotations

import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
    FIXED_NOW,
    install_config,
    make_config,
    make_seams,
    make_state,
)
from _usage_fakes import (  # noqa: E402 - same bootstrap
    FIVE_HOUR_LIMIT,
    READ_AT,
    SCOPED_LIMIT,
    WEEKLY_LIMIT,
    make_usage,
)
from state_store import (  # noqa: E402 - same bootstrap
    EMPTY_TARGET_STATE,
    PrimerState,
    save_state,
)
from status_html import render_status_html  # noqa: E402 - same bootstrap
from status_view import format_local, format_status  # noqa: E402 - same bootstrap
from usage_record import UsageRecord  # noqa: E402 - same bootstrap
from usage_view import usage_rows  # noqa: E402 - same bootstrap
from usage_window_primer import EXIT_OK, main  # noqa: E402 - same bootstrap

_ALL_LIMITS = (FIVE_HOUR_LIMIT, WEEKLY_LIMIT, SCOPED_LIMIT)
_RESETS = "resets 2026-01-05T20:00:00+00:00"


def _rows(usage: UsageRecord | None) -> list[tuple[str, str]]:
    """The rows for *usage*, its moments shown as plain ISO text."""
    return usage_rows(usage, now=FIXED_NOW, show_moment=lambda at: at.isoformat())


def _state_with(target_id: str, usage: UsageRecord | None) -> PrimerState:
    """A state in which only *target_id* holds a usage read."""
    return make_state(**{target_id: replace(EMPTY_TARGET_STATE, usage=usage)})


class UsageRowsTest(unittest.TestCase):
    """The rows one usage record is shown as."""

    def test_each_limit_reads_as_percent_left_with_its_reset(self) -> None:
        self.assertEqual(
            _rows(make_usage(*_ALL_LIMITS)),
            [
                ("5-hour", "90% left (resets 2026-01-01T17:00:00+00:00)"),
                ("Weekly", f"65% left ({_RESETS})"),
                ("Weekly Fable", f"80% left ({_RESETS})"),
            ],
        )

    def test_a_missing_five_hour_limit_is_said_and_not_guessed(self) -> None:
        self.assertEqual(
            _rows(make_usage(WEEKLY_LIMIT)),
            [("5-hour", "not reported"), ("Weekly", f"65% left ({_RESETS})")],
        )

    def test_a_reset_that_is_unknown_or_past_is_left_out(self) -> None:
        for reset in (None, FIXED_NOW, FIXED_NOW - timedelta(hours=1)):
            with self.subTest(reset=reset):
                usage = make_usage(replace(FIVE_HOUR_LIMIT, resets_at=reset))
                self.assertEqual(_rows(usage), [("5-hour", "90% left")])

    def test_signed_out_shows_none_of_the_old_numbers(self) -> None:
        usage = make_usage(*_ALL_LIMITS, status="signed_out")
        self.assertEqual(_rows(usage), [("usage", "signed out")])

    def test_a_failed_read_keeps_the_old_numbers_and_dates_them(self) -> None:
        rows = _rows(make_usage(*_ALL_LIMITS, status="failed"))
        self.assertEqual(len(rows), 4)
        self.assertEqual(
            rows[-1], ("last read", f"{READ_AT.isoformat()} (the newest read failed)")
        )
        undated = _rows(make_usage(WEEKLY_LIMIT, status="failed", read_at=None))
        self.assertEqual(undated[-1][1], "unknown (the newest read failed)")

    def test_nothing_to_show_says_why(self) -> None:
        failed = make_usage(status="failed", read_at=None)
        self.assertEqual(_rows(failed), [("usage", "couldn't read usage")])
        self.assertEqual(_rows(None), [("usage", "waiting for first reading")])


class StatusTextUsageTest(unittest.TestCase):
    """`--mode status` sections."""

    def _section(
        self, heading: str, state: PrimerState, *, pings: bool, shown: bool = True
    ) -> str:
        """The text of the agy_3p section, which must be headed *heading*."""
        config = make_config(
            enabled=("agy_3p",) if pings else (),
            show_usage=("agy_3p",) if shown else (),
        )
        text = format_status(config, state, now=FIXED_NOW, state_dir=Path("/fake"))
        return text.split(f"[{heading}]\n")[1].split("\n\n")[0]

    def test_a_usage_only_target_shows_usage_with_pings_off(self) -> None:
        usage = make_usage(*_ALL_LIMITS, display_name="Antigravity Claude")
        section = self._section(
            "Antigravity Claude", _state_with("agy_3p", usage), pings=False
        )
        assert WEEKLY_LIMIT.resets_at is not None
        self.assertIn("pings         off", section)
        self.assertIn(
            f"Weekly        65% left (resets {format_local(WEEKLY_LIMIT.resets_at)})",
            section,
        )
        self.assertNotIn("next ping due", section)
        self.assertNotIn("health", section)

    def test_with_both_on_usage_replaces_the_ping_quota_rows(self) -> None:
        target = replace(
            EMPTY_TARGET_STATE,
            usage=make_usage(*_ALL_LIMITS),
            five_hour_remaining=0.5,
            weekly_remaining=0.5,
        )
        state = make_state(agy_3p=target)
        section = self._section("Antigravity other models", state, pings=True)
        self.assertIn("next ping due", section)
        self.assertIn("90% left", section)
        self.assertNotIn("50%", section)
        hidden = self._section(
            "Antigravity other models", state, pings=True, shown=False
        )
        self.assertIn("50%", hidden)
        self.assertNotIn("% left", hidden)

    def test_a_usage_problem_never_changes_the_exit_code(self) -> None:
        state = _state_with("claude", make_usage(status="signed_out"))
        for enabled in ((), ("claude",)):
            with self.subTest(enabled=enabled), tempfile.TemporaryDirectory() as tmp:
                state_dir = Path(tmp).resolve() / "state"
                install_config(state_dir, enabled=enabled, show_usage=("claude",))
                save_state(state_dir, state)
                answers = {
                    ("/usr/bin/id", "-u"): [(0, "501\n", "")],
                    ("/bin/launchctl", "print"): [(113, "", "not found")],
                }
                seams, _runner, out, _err = make_seams(Path(tmp), answers)
                argv = ["--mode", "status", "--state-dir", str(state_dir)]
                self.assertEqual(main(argv, seams=seams), EXIT_OK)
                self.assertIn("signed out", out.getvalue())


class StatusHtmlUsageTest(unittest.TestCase):
    """The page's cards, sidebar, headline and config table."""

    def _render(
        self,
        state: PrimerState,
        *,
        enabled: tuple[str, ...] = (),
        show_usage: tuple[str, ...] = ("agy_3p",),
        agent_enabled: bool | None = None,
    ) -> str:
        return render_status_html(
            make_config(enabled=enabled, show_usage=show_usage),
            state,
            ["2026-01-01T12:00:00+00:00 agy_3p ok window_ends_at=none fine"],
            now=FIXED_NOW,
            state_dir_label="~/fake",
            agent_enabled=agent_enabled,
        )

    def test_a_usage_only_target_gets_a_card_with_its_limits(self) -> None:
        usage = make_usage(*_ALL_LIMITS, display_name="Antigravity Claude")
        html = self._render(_state_with("agy_3p", usage))
        # The card, the sidebar, both log tables and the config table use the read name.
        self.assertGreaterEqual(html.count("Antigravity Claude"), 5)
        self.assertNotIn("Antigravity other models", html)
        self.assertIn('<span class="st">Usage only</span>', html)
        self.assertIn("Showing usage; pings are off", html)
        self.assertIn("<dt>Weekly Fable</dt>", html)
        self.assertIn("65% left (resets 2026-01-05T20:00:00+00:00)", html)
        self.assertNotIn("Next ping", html)
        self.assertEqual(html.count('class="card target-card off"'), 2)

    def test_a_usage_problem_is_plain_but_never_the_headline(self) -> None:
        for status, chip in (("signed_out", "Signed out"), ("failed", "Read failed")):
            with self.subTest(status=status):
                state = _state_with("agy_3p", make_usage(status=status))
                html = self._render(state)
                self.assertIn(f'<span class="st warn">{chip}</span>', html)
                self.assertIn("Showing usage; pings are off", html)
                overview_tab = html.split('for="t-overview"')[1].split("</label>")[0]
                self.assertNotIn("att", overview_tab)

    def test_a_pinged_target_shows_usage_in_place_of_the_quota_rows(self) -> None:
        state = _state_with("agy_3p", make_usage(WEEKLY_LIMIT))
        html = self._render(state, enabled=("agy_3p",))
        self.assertIn("Next ping", html)
        self.assertIn("<dt>5-hour</dt>", html)
        self.assertNotIn("Weekly remaining", html)
        self.assertNotIn("Showing usage; pings are off", html)

    def test_an_agent_switched_off_still_turns_every_card_off(self) -> None:
        state = _state_with("agy_3p", make_usage(WEEKLY_LIMIT))
        html = self._render(state, agent_enabled=False)
        self.assertEqual(html.count("Agent switched off"), 3)
        self.assertNotIn("65% left", html)

    def test_the_config_table_separates_the_two_settings(self) -> None:
        html = self._render(make_state(), enabled=("claude",))
        table = html.split('id="p-config"')[1]
        self.assertIn("<th>Send pings</th>", table)
        self.assertIn("<th>Show usage</th>", table)
        claude = table.split("Claude</td>")[1].split("</tr>")[0]
        self.assertIn(
            '<td><span class="st">yes</span></td><td><span class="st off">no</span></td>',
            claude,
        )


if __name__ == "__main__":
    unittest.main()
