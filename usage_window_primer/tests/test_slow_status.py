"""`--mode status` and `status.html`: a slow answer stays quiet until it is overdue."""

from __future__ import annotations

import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
    FIXED_NOW,
    install_config,
    make_config,
    make_seams,
    make_state,
)
from _usage_fakes import FIVE_HOUR_LIMIT, make_usage  # noqa: E402 - same bootstrap
from ping_output import OUTCOME_TIMED_OUT  # noqa: E402 - same bootstrap
from slow_rule import is_overdue  # noqa: E402 - same bootstrap
from state_store import (  # noqa: E402 - same bootstrap
    EMPTY_TARGET_STATE,
    PrimerState,
    TargetState,
    save_state,
)
from status_html import render_status_html  # noqa: E402 - same bootstrap
from status_view import format_local, format_status  # noqa: E402 - same bootstrap
from usage_record import (  # noqa: E402 - same bootstrap
    STATUS_TIMED_OUT,
    UsageLimit,
    UsageRecord,
)
from usage_view import usage_rows  # noqa: E402 - same bootstrap
from usage_window_primer import EXIT_FAILED, EXIT_OK, main  # noqa: E402 - same bootstrap

_HOUR = timedelta(hours=1)
_RECENT = FIXED_NOW - timedelta(minutes=59)
_OVERDUE = FIXED_NOW - _HOUR


def _slow_ping(since: datetime | None, failures: int = 3) -> TargetState:
    """A target whose pings have timed out *failures* times, since *since*."""
    return replace(
        EMPTY_TARGET_STATE,
        last_outcome=OUTCOME_TIMED_OUT,
        consecutive_failures=failures,
        slow_since=since,
    )


def _slow_usage(
    *limits: UsageLimit,
    read_at: datetime | None = None,
    slow_since: datetime | None = None,
) -> UsageRecord:
    """A usage read that timed out, keeping *limits* from the one at *read_at*."""
    return make_usage(
        *limits, status=STATUS_TIMED_OUT, read_at=read_at, slow_since=slow_since
    )


class OverdueTest(unittest.TestCase):
    """The one hour a slow answer is given."""

    def test_an_hour_is_the_limit_and_an_unknown_start_is_past_it(self) -> None:
        for since, overdue in (
            (_RECENT, False),
            (_OVERDUE, True),
            (FIXED_NOW + timedelta(minutes=5), False),
            # Past any clock's drift, the clock moved back: the hour would never end.
            (FIXED_NOW + timedelta(minutes=5, seconds=1), True),
            (None, True),
        ):
            with self.subTest(since=since):
                self.assertIs(is_overdue(since, FIXED_NOW), overdue)


class SlowTextTest(unittest.TestCase):
    """`--mode status`."""

    def _status(self, target: TargetState) -> tuple[int, str]:
        """The exit code and text of a real status run with *target* as Claude's state."""
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp).resolve() / "state"
            install_config(state_dir)
            save_state(state_dir, make_state(claude=target))
            answers = {
                ("/usr/bin/id", "-u"): [(0, "501\n", "")],
                ("/bin/launchctl", "print"): [(113, "", "not found")],
            }
            seams, _runner, out, _err = make_seams(Path(tmp), answers)
            argv = ["--mode", "status", "--state-dir", str(state_dir)]
            return main(argv, seams=seams), out.getvalue()

    def test_health_is_ok_then_slow_then_failing(self) -> None:
        since = f"slow (no answer since {format_local(_OVERDUE)})"
        for target, code, health in (
            (_slow_ping(_RECENT), EXIT_OK, "ok"),
            (_slow_ping(_OVERDUE), EXIT_OK, since),
            (_slow_ping(None), EXIT_OK, "slow (no answer since unknown)"),
            (_slow_ping(_RECENT, 12), EXIT_FAILED, "failing (12 pings in a row)"),
        ):
            with self.subTest(health=health):
                got, text = self._status(target)
                self.assertEqual(got, code)
                self.assertRegex(text, rf"(?m)^  health +{_escaped(health)}$")

    def test_an_attempt_with_no_recorded_time_is_unknown(self) -> None:
        text = format_status(
            make_config(),
            make_state(claude=_slow_ping(_RECENT)),
            now=FIXED_NOW,
            state_dir=Path("/fake"),
        )
        self.assertRegex(text, r"last attempt +unknown \(timed_out\)")

    def test_usage_rows_date_the_read_and_say_slow_only_when_overdue(self) -> None:
        recent, overdue = _RECENT.isoformat(), _OVERDUE.isoformat()
        for usage, row in (
            (_slow_usage(FIVE_HOUR_LIMIT, read_at=_RECENT), ("last read", recent)),
            (
                _slow_usage(FIVE_HOUR_LIMIT, read_at=_OVERDUE),
                ("last read", f"{overdue} (slow to answer)"),
            ),
            (_slow_usage(slow_since=_RECENT), ("usage", "slow to answer")),
            (
                _slow_usage(slow_since=_OVERDUE),
                ("usage", f"slow to answer since {overdue}"),
            ),
            (_slow_usage(), ("usage", "slow to answer since unknown")),
        ):
            with self.subTest(row=row):
                rows = usage_rows(
                    usage, now=FIXED_NOW, show_moment=lambda at: at.isoformat()
                )
                self.assertEqual(rows[-1], row)


def _escaped(text: str) -> str:
    """*text* with the parentheses and plus signs a pattern would read as its own."""
    return text.replace("(", r"\(").replace(")", r"\)").replace("+", r"\+")


class SlowPageTest(unittest.TestCase):
    """`status.html`: the chip, the two tabs' tones, and the log's pill."""

    def _render(
        self,
        state: PrimerState,
        *,
        enabled: tuple[str, ...] = ("claude",),
        show_usage: tuple[str, ...] = (),
    ) -> str:
        """The page, its log holding one timed-out ping."""
        return render_status_html(
            make_config(enabled=enabled, show_usage=show_usage),
            state,
            ["2026-01-01T13:00:00+00:00 claude timed_out window_ends_at=none slow"],
            now=FIXED_NOW,
            state_dir_label="~/fake",
        )

    def _tab(self, html: str, key: str) -> str:
        """The label of the tab *key*."""
        return html.split(f'<label class="tab" for="t-{key}">')[1].split("</label>")[0]

    def test_slow_pings_are_quiet_until_overdue_or_a_streak(self) -> None:
        window_open = replace(_slow_ping(_RECENT), window_ends_at=FIXED_NOW + _HOUR)
        for target, chip, attention in (
            (_slow_ping(_RECENT), '<span class="st">Waiting</span>', False),
            (window_open, '<span class="st">Open</span>', False),
            (_slow_ping(_OVERDUE), '<span class="st warn">Slow</span>', True),
            (_slow_ping(_RECENT, 12), '<span class="st bad">Failing</span>', True),
        ):
            with self.subTest(chip=chip):
                html = self._render(make_state(claude=target))
                self.assertIn(chip, html)
                for key in ("overview", "log"):
                    self.assertIs("attn" in self._tab(html, key), attention)

    def test_a_timed_out_log_line_has_a_neutral_pill(self) -> None:
        html = self._render(make_state())
        self.assertIn('<span class="st off">timed_out</span>', html)

    def test_a_usage_only_target_is_quiet_until_its_read_is_overdue(self) -> None:
        for usage, chip in (
            (_slow_usage(read_at=_RECENT), '<span class="st">Usage only</span>'),
            (_slow_usage(slow_since=_RECENT), '<span class="st">Usage only</span>'),
            (_slow_usage(read_at=_OVERDUE), '<span class="st warn">Slow</span>'),
        ):
            with self.subTest(usage=usage):
                target = replace(EMPTY_TARGET_STATE, usage=usage)
                html = self._render(
                    make_state(claude=target), enabled=(), show_usage=("claude",)
                )
                self.assertIn(chip, html)


if __name__ == "__main__":
    unittest.main()
