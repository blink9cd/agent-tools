"""Sleep is not slowness: the hour a slow answer is given skips a gap in checking.

The night here is nine hours long and ends at ``FIXED_NOW``. The poll interval is 15 minutes
throughout, so the hour is up before the twelfth slow ping in a row could be.
"""

from __future__ import annotations

import re
import sys
import tempfile
import unittest
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
    FAKE_CLAUDE,
    FIXED_NOW,
    PRIVATE_DIR_MODE,
    make_config,
    make_seams,
    make_state,
)
from _fakes import RunResult  # noqa: E402 - same bootstrap
from _usage_fakes import WEEKLY_LIMIT, make_usage  # noqa: E402 - same bootstrap
import awake_since as _awake_since  # noqa: E402 - same bootstrap
import check_gap  # noqa: E402 - same bootstrap
from ping_output import OUTCOME_TIMED_OUT  # noqa: E402 - same bootstrap
from slow_rule import is_read_overdue  # noqa: E402 - same bootstrap
from state_store import (  # noqa: E402 - same bootstrap
    EMPTY_TARGET_STATE,
    StoreError,
    TargetState,
    load_state,
    parse_state,
    save_config,
    save_state,
)
from status_html import STATUS_HTML_FILENAME  # noqa: E402 - same bootstrap
from status_view import format_local  # noqa: E402 - same bootstrap
from tick_lock import tick_lock  # noqa: E402 - same bootstrap
from usage_record import (  # noqa: E402 - same bootstrap
    STATUS_TIMED_OUT,
    UsageRecord,
    usage_payload,
)
from usage_tick import CLAUDE_READ_INTERVAL  # noqa: E402 - same bootstrap
from usage_window_primer import EXIT_FAILED, EXIT_OK, main  # noqa: E402 - same bootstrap

_MINUTE = timedelta(minutes=1)
_HOUR = timedelta(hours=1)
_POLL_MINUTES = 15
_POLL = _POLL_MINUTES * _MINUTE
_BEDTIME = FIXED_NOW - 9 * _HOUR
_SLOW_FROM = _BEDTIME - 30 * _MINUTE
_TIMED_OUT: RunResult = (124, "", "timed out after 120s")
_ANSWERS: dict[tuple[str, str], list[RunResult]] = {
    (FAKE_CLAUDE, "-p"): [_TIMED_OUT],
    (FAKE_CLAUDE, "/usage"): [_TIMED_OUT],
    ("/usr/bin/id", "-u"): [(0, "501\n", "")],
    ("/bin/launchctl", "print"): [(0, "state = running\n", "")],
}
_GAP_SWIFT = (
    Path(__file__).resolve().parents[2]
    / "usage_window_primer_menubar/app/Sources/PrimerCore/CheckGap.swift"
)


def _slow_target(usage: UsageRecord | None = None) -> TargetState:
    """Claude, slow for the half hour before bedtime and not asked since."""
    return replace(
        EMPTY_TARGET_STATE,
        last_outcome=OUTCOME_TIMED_OUT,
        consecutive_failures=2,
        slow_since=_SLOW_FROM,
        last_attempt_at=_BEDTIME,
        usage=usage,
    )


def _slow_read() -> UsageRecord:
    """A usage read last good before bedtime, and slow at bedtime."""
    return make_usage(
        WEEKLY_LIMIT,
        status=STATUS_TIMED_OUT,
        checked_at=_BEDTIME,
        read_at=_SLOW_FROM,
        slow_since=_BEDTIME,
    )


class _GapCase(unittest.TestCase):
    """A private state directory, and the CLI over it at any moment."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.state_dir = (self.home / "state").resolve()
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _start(self, target: TargetState, *, show_usage: bool = False) -> None:
        """Ping Claude every 15 minutes, from *target*."""
        shown = ("claude",) if show_usage else ()
        config = make_config(poll_minutes=_POLL_MINUTES, show_usage=shown)
        save_config(self.state_dir, config)
        save_state(self.state_dir, make_state(claude=target))

    def _run(
        self, mode: str, now: datetime, awake_since: datetime | None = None
    ) -> tuple[int, str]:
        """Run one *mode*, every Claude command timing out; its exit code and output."""
        seams, _runner, out, _err = make_seams(
            self.home, dict(_ANSWERS), now=now, awake_since=awake_since
        )
        argv = ["--mode", mode, "--state-dir", str(self.state_dir)]
        return main(argv, seams=seams), out.getvalue()

    def _codes(self, *offsets: timedelta) -> list[int]:
        """The exit codes of slow ticks at each of *offsets* from ``FIXED_NOW``."""
        return [self._run("tick", FIXED_NOW + offset)[0] for offset in offsets]

    def _claude(self) -> TargetState:
        """Claude's recorded state."""
        return load_state(self.state_dir).targets["claude"]


class GapTickTest(_GapCase):
    """What the ticks record and answer."""

    def test_the_first_slow_tick_after_a_night_starts_the_hour_again(self) -> None:
        self._start(_slow_target())
        self.assertEqual(
            self._codes(0 * _MINUTE, _POLL, 2 * _POLL, 45 * _MINUTE - _MINUTE),
            [EXIT_OK] * 4,
        )
        self.assertEqual(self._codes(45 * _MINUTE), [EXIT_FAILED])

    def test_the_true_age_is_kept_and_shown(self) -> None:
        self._start(_slow_target())
        self._codes(0 * _MINUTE)
        self.assertEqual(self._claude().slow_since, _SLOW_FROM)
        self.assertEqual(self._claude().slow_counted_from, FIXED_NOW - _POLL)
        _code, text = self._run("status", FIXED_NOW + _HOUR)
        self.assertIn(f"slow (no answer since {format_local(_SLOW_FROM)})", text)

    def test_ordinary_running_is_overdue_at_exactly_an_hour(self) -> None:
        # Every tick starting well past its slot, as on a machine where each is slow.
        for step in (15, 20, 30):
            with self.subTest(step=step):
                self._start(EMPTY_TARGET_STATE)
                before = [minute * _MINUTE for minute in range(0, 60, step)]
                self.assertEqual(self._codes(*before), [EXIT_OK] * len(before))
                self.assertEqual(self._codes(_HOUR), [EXIT_FAILED])
                self.assertIsNone(self._claude().slow_counted_from)

    def test_a_run_that_starts_later_owes_nothing_to_an_old_gap(self) -> None:
        stale = FIXED_NOW + _HOUR
        self._start(replace(EMPTY_TARGET_STATE, slow_counted_from=stale))
        self._codes(0 * _MINUTE)
        self.assertIsNone(self._claude().slow_counted_from)

    def test_a_slow_read_after_a_night_is_not_overdue_yet(self) -> None:
        good = make_usage(WEEKLY_LIMIT, checked_at=_BEDTIME, read_at=_BEDTIME)
        for name, before in (("good", good), ("already slow", _slow_read())):
            with self.subTest(name):
                self._start(_slow_target(before), show_usage=True)
                self._codes(0 * _MINUTE)
                usage = self._claude().usage
                assert usage is not None
                self.assertEqual(usage.status, STATUS_TIMED_OUT)
                self.assertEqual(usage.read_at, before.read_at)
                start = FIXED_NOW - CLAUDE_READ_INTERVAL
                self.assertFalse(is_read_overdue(usage, start + 59 * _MINUTE))
                self.assertTrue(is_read_overdue(usage, start + _HOUR))


class GapReaderTest(_GapCase):
    """What is shown when nothing has checked yet since the machine woke."""

    def setUp(self) -> None:
        super().setUp()
        self._start(_slow_target(_slow_read()), show_usage=True)

    def _is_slow(self, awake_since: datetime | None) -> bool:
        """Whether both readers call the target slow, given when the machine woke."""
        _code, text = self._run("status", FIXED_NOW, awake_since)
        self._run("render-status", FIXED_NOW, awake_since)
        page = (self.state_dir / STATUS_HTML_FILENAME).read_text(encoding="utf-8")
        shown = "slow (no answer since" in text
        self.assertIs("(slow to answer)" in text, shown)
        self.assertIs('<span class="st warn">Slow</span>' in page, shown)
        return shown

    def test_waking_is_quiet_until_the_schedule_has_had_its_hour(self) -> None:
        self.assertFalse(self._is_slow(FIXED_NOW))
        self.assertFalse(self._is_slow(FIXED_NOW - 44 * _MINUTE))
        self.assertTrue(self._is_slow(FIXED_NOW - 45 * _MINUTE))

    def test_a_schedule_stopped_while_awake_goes_on_showing(self) -> None:
        woke_before_the_last_check = _BEDTIME - _HOUR
        for awake_since in (woke_before_the_last_check, None):
            with self.subTest(awake_since=awake_since):
                self.assertTrue(self._is_slow(awake_since))

    def test_a_tick_skipped_right_after_waking_is_not_a_failed_one(self) -> None:
        for awake_since, code in ((FIXED_NOW, EXIT_OK), (None, EXIT_FAILED)):
            with self.subTest(awake_since=awake_since):
                with tick_lock(self.state_dir) as held:
                    self.assertTrue(held)
                    got, _text = self._run("tick", FIXED_NOW, awake_since)
                self.assertEqual(got, code)

    def test_a_page_with_no_config_still_renders(self) -> None:
        (self.state_dir / "config.json").unlink()
        self.assertEqual(self._run("render-status", FIXED_NOW, FIXED_NOW)[0], EXIT_OK)


class GapRuleTest(unittest.TestCase):
    """The limit on what counts as a gap, and the file it is kept in."""

    def test_a_target_never_pinged_or_read_has_no_gap(self) -> None:
        state = make_state(
            claude=replace(EMPTY_TARGET_STATE, slow_since=_SLOW_FROM),
            agy_3p=replace(EMPTY_TARGET_STATE, last_attempt_at=_BEDTIME),
        )
        self.assertEqual(check_gap.count_after_gap(state, FIXED_NOW, 5), state)

    def test_a_gap_is_longer_than_an_interval_and_the_slowest_tick(self) -> None:
        for poll_minutes in (5, 60):
            limit = timedelta(minutes=poll_minutes) + check_gap.LATE_SLACK
            for age, start in (
                (limit, None),
                (limit + _MINUTE, FIXED_NOW - timedelta(minutes=poll_minutes)),
            ):
                with self.subTest(poll_minutes=poll_minutes, age=age):
                    target = replace(_slow_target(), last_attempt_at=FIXED_NOW - age)
                    after = check_gap.count_after_gap(
                        make_state(claude=target), FIXED_NOW, poll_minutes
                    )
                    self.assertEqual(after.targets["claude"].slow_counted_from, start)

    def test_only_the_selected_targets_are_counted_again(self) -> None:
        state = make_state(claude=_slow_target(), agy_3p=_slow_target())
        after = check_gap.count_after_gap(state, FIXED_NOW, 5, ("claude",))
        self.assertIsNotNone(after.targets["claude"].slow_counted_from)
        self.assertIsNone(after.targets["agy_3p"].slow_counted_from)

    def test_doctor_does_not_flag_slow_overdue_right_after_sleep_gap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "state"
            state_dir.mkdir(mode=PRIVATE_DIR_MODE)
            claude_bin = root / "claude"
            claude_bin.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
            claude_bin.chmod(0o700)
            save_config(
                state_dir,
                make_config(
                    poll_minutes=_POLL_MINUTES,
                    enabled=("claude",),
                    claude_path=str(claude_bin),
                ),
            )
            save_state(state_dir, make_state(claude=_slow_target()))
            seams, _r, out, _e = make_seams(
                root,
                {
                    ("/usr/bin/id", "-u"): [(0, "501\n", "")],
                    ("/bin/launchctl", "print"): [(0, "state = running\n", "")],
                },
                claude=str(claude_bin),
                awake_since=FIXED_NOW,
            )
            code = main(
                [
                    "--mode",
                    "doctor",
                    "--state-dir",
                    str(state_dir),
                    "--format",
                    "json",
                ],
                seams=seams,
            )
            self.assertEqual(code, EXIT_OK)
            self.assertNotIn("overdue", out.getvalue())

    def test_the_tray_counts_by_the_same_numbers(self) -> None:
        source = _GAP_SWIFT.read_text(encoding="utf-8")
        for name, expected in (
            ("lateSlack", check_gap.LATE_SLACK),
            ("claudeReadInterval", CLAUDE_READ_INTERVAL),
        ):
            with self.subTest(name):
                found = re.search(rf"{name}: TimeInterval = (\d+)", source)
                assert found is not None
                self.assertEqual(int(found[1]), expected.total_seconds())


class GapStateFileTest(unittest.TestCase):
    """``slow_counted_from`` in ``state.json``."""

    def _state_file(
        self, change: Callable[[dict[str, object]], object]
    ) -> dict[str, object]:
        """A state payload whose target and usage have each been through *change*."""
        usage = usage_payload(make_usage(WEEKLY_LIMIT))
        assert usage is not None
        target: dict[str, object] = {"consecutive_failures": 0, "usage": usage}
        change(usage)
        change(target)
        return {"format": 2, "targets": {"claude": target}}

    def test_it_round_trips(self) -> None:
        usage = replace(make_usage(WEEKLY_LIMIT), slow_counted_from=FIXED_NOW)
        target = replace(
            EMPTY_TARGET_STATE, usage=usage, slow_counted_from=FIXED_NOW - _HOUR
        )
        with tempfile.TemporaryDirectory() as tmp:
            save_state(Path(tmp), make_state(claude=target))
            self.assertEqual(load_state(Path(tmp)).targets["claude"], target)

    def test_an_older_file_without_it_loads(self) -> None:
        payload = self._state_file(lambda part: part.pop("slow_counted_from", None))
        claude = parse_state(payload).targets["claude"]
        self.assertIsNone(claude.slow_counted_from)
        self.assertEqual(claude.usage, make_usage(WEEKLY_LIMIT))

    def test_a_malformed_one_is_refused(self) -> None:
        for bad in ("yesterday", 5):
            with self.subTest(bad=bad), self.assertRaises(StoreError):
                parse_state(
                    self._state_file(lambda part: part.update(slow_counted_from=bad))
                )


class AwakeSinceTest(unittest.TestCase):
    """The moment this machine last woke or started."""

    def test_it_is_unknown_off_the_mac(self) -> None:
        self.assertIsNone(_awake_since.awake_since("linux"))

    @unittest.skipUnless(sys.platform == "darwin", "reads this Mac's own kernel")
    def test_on_a_mac_it_is_a_moment_already_past(self) -> None:
        since = _awake_since.awake_since()
        assert since is not None
        self.assertLess(since, datetime.now(since.tzinfo))
        self.assertIsNone(_awake_since._latest("kern.no-such-value"))


if __name__ == "__main__":
    unittest.main()
