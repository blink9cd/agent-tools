"""A timeout keeps the last answer, good or bad, and only a ping that got through says so."""

from __future__ import annotations

import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
    FAKE_AGY,
    FAKE_CLAUDE,
    FIXED_NOW,
    PRIVATE_DIR_MODE,
    install_config,
    make_config,
    make_seams,
    make_state,
)
from _fakes import (  # noqa: E402 - same bootstrap
    RunResult,
    agy_usage_json,
    allow_notifications,
    read_alert_notice,
)
from _usage_fakes import WEEKLY_LIMIT, make_usage  # noqa: E402 - same bootstrap
from failure_alert import alert_for_transition  # noqa: E402 - same bootstrap
import app_handoff  # noqa: E402 - failure_alert's bootstrap put it on sys.path
from ping_output import (  # noqa: E402 - same bootstrap
    OUTCOME_FAILED,
    OUTCOME_LIMITED,
    OUTCOME_OK,
    OUTCOME_SIGNED_OUT,
    OUTCOME_TIMED_OUT,
    PingOutcome,
)
from slow_rule import has_ping_trouble, is_tick_failed  # noqa: E402 - same bootstrap
from state_store import (  # noqa: E402 - same bootstrap
    EMPTY_TARGET_STATE,
    LOG_FILENAME,
    TargetState,
    load_state,
    save_state,
)
from status_html import render_status_html  # noqa: E402 - same bootstrap
from status_view import format_local, format_status  # noqa: E402 - same bootstrap
from usage_record import (  # noqa: E402 - same bootstrap
    STATUS_FAILED,
    STATUS_SIGNED_OUT,
    STATUS_TIMED_OUT,
    failed_read,
)
from usage_window_primer import EXIT_FAILED, EXIT_OK, main  # noqa: E402 - same bootstrap
from window_rules import (  # noqa: E402 - same bootstrap
    OUTCOME_WEEKLY_GUARDED,
    apply_outcome,
    apply_weekly_guard,
    record_manual_last_run,
)

_MINUTE = timedelta(minutes=1)
_HOUR = timedelta(hours=1)
_SLOW = PingOutcome(OUTCOME_TIMED_OUT, None, "exit 124: timed out after 120s")
_FAILED = PingOutcome(OUTCOME_FAILED, None, "exit 1: offline")
_TIMED_OUT: RunResult = (124, "", "timed out after 120s")
_OFFLINE: RunResult = (1, "", "offline")
_AGY_READ = (FAKE_AGY, "usage")
_AGY_PING = (FAKE_AGY, "--print")
_CLAUDE_PING = (FAKE_CLAUDE, "-p")
_CLAUDE_AUTH = (FAKE_CLAUDE, "auth")
_NOTIFY = (app_handoff.OPEN, app_handoff.OPEN_BACKGROUND)
_SHOWN: RunResult = (0, "", "")
_FLOOR = 0.2
_BELOW_FLOOR: RunResult = (0, agy_usage_json(gemini_weekly_rem=0.1), "")
_ABOVE_FLOOR: RunResult = (0, agy_usage_json(gemini_weekly_rem=0.5), "")
_OPEN: RunResult = (
    0,
    agy_usage_json(gemini_5h_rem=0.9, gemini_5h_reset="2026-01-01T17:00:00Z"),
    "",
)


def _slow_after(
    outcome: str, *, since: datetime = FIXED_NOW, failures: int = 1
) -> TargetState:
    """A target whose last answer was *outcome*, slow *failures* times from *since*."""
    return replace(
        EMPTY_TARGET_STATE,
        last_outcome=outcome,
        consecutive_failures=failures,
        slow_since=since,
        last_attempt_at=FIXED_NOW,
    )


class KeptAnswerTest(unittest.TestCase):
    """What one timeout records over each earlier answer."""

    def test_a_failure_or_a_pause_is_kept_and_the_timeout_still_counts(self) -> None:
        for outcome in (
            OUTCOME_FAILED,
            OUTCOME_SIGNED_OUT,
            OUTCOME_LIMITED,
            OUTCOME_WEEKLY_GUARDED,
        ):
            with self.subTest(outcome=outcome):
                before = replace(
                    EMPTY_TARGET_STATE, last_outcome=outcome, consecutive_failures=2
                )
                after = apply_outcome(before, _SLOW, FIXED_NOW)
                self.assertEqual(
                    (after.last_outcome, after.consecutive_failures, after.slow_since),
                    (outcome, 3, FIXED_NOW),
                )

    def test_after_a_good_answer_or_none_it_is_timed_out(self) -> None:
        for outcome in (None, OUTCOME_OK, OUTCOME_TIMED_OUT):
            with self.subTest(outcome=outcome):
                before = replace(EMPTY_TARGET_STATE, last_outcome=outcome)
                after = apply_outcome(before, _SLOW, FIXED_NOW)
                self.assertEqual(after.last_outcome, OUTCOME_TIMED_OUT)

    def test_a_sign_out_keeps_the_moment_it_began(self) -> None:
        paused = apply_outcome(
            EMPTY_TARGET_STATE, PingOutcome(OUTCOME_SIGNED_OUT, None, ""), FIXED_NOW
        )
        after = apply_outcome(paused, _SLOW, FIXED_NOW + _MINUTE)
        self.assertEqual(after.signed_out_since, FIXED_NOW)

    def test_a_usage_read_that_failed_or_was_signed_out_stays_so(self) -> None:
        for status in (STATUS_FAILED, STATUS_SIGNED_OUT):
            with self.subTest(status=status):
                before = make_usage(WEEKLY_LIMIT, status=status)
                first = failed_read(before, STATUS_TIMED_OUT, now=FIXED_NOW)
                later = FIXED_NOW + _MINUTE
                second = failed_read(first, STATUS_TIMED_OUT, now=later)
                self.assertEqual(
                    second, replace(before, checked_at=later, slow_since=FIXED_NOW)
                )


class KeptVerdictTest(unittest.TestCase):
    """The exit code, `--mode status`, and `status.html` over a kept answer."""

    def _health(self, target: TargetState) -> str:
        """The `health` row of a status report on *target*."""
        text = format_status(
            make_config(),
            make_state(claude=target),
            now=FIXED_NOW,
            state_dir=Path("/fake"),
        )
        (line,) = [row for row in text.splitlines() if row.startswith("  health")]
        return line.split(None, 1)[1]

    def _page(self, target: TargetState) -> str:
        """`status.html` for *target* as Claude's state."""
        return render_status_html(
            make_config(),
            make_state(claude=target),
            [],
            now=FIXED_NOW,
            state_dir_label="~/fake",
        )

    def test_failures_alternating_with_timeouts_never_look_healthy(self) -> None:
        target = EMPTY_TARGET_STATE
        for count, outcome in enumerate((_FAILED, _SLOW) * 5, start=1):
            target = apply_outcome(target, outcome, FIXED_NOW)
            with self.subTest(count=count):
                self.assertEqual(target.consecutive_failures, count)
                self.assertTrue(is_tick_failed(target, FIXED_NOW))
                self.assertTrue(has_ping_trouble(target, FIXED_NOW))
                self.assertIn('<span class="st warn">Degraded', self._page(target))

    def test_a_good_or_paused_answer_is_quiet_for_an_hour(self) -> None:
        slow = f"slow (no answer since {format_local(FIXED_NOW - _HOUR)})"
        guarded = "guarded (weekly floor reached)"
        for outcome, quiet, overdue in (
            (OUTCOME_OK, "ok", slow),
            (OUTCOME_LIMITED, "ok", slow),
            (OUTCOME_WEEKLY_GUARDED, guarded, f"{guarded}, {slow}"),
        ):
            for age, health in ((59 * _MINUTE, quiet), (_HOUR, overdue)):
                with self.subTest(outcome=outcome, age=age):
                    target = _slow_after(outcome, since=FIXED_NOW - age)
                    self.assertEqual(self._health(target), health)
                    late = age >= _HOUR
                    self.assertIs(is_tick_failed(target, FIXED_NOW), late)
                    self.assertIs(has_ping_trouble(target, FIXED_NOW), late)

    def test_the_page_keeps_the_weekly_pause_and_shows_other_slowness(self) -> None:
        old = FIXED_NOW - _HOUR
        for target, chip in (
            (_slow_after(OUTCOME_LIMITED), '<span class="st">Waiting'),
            (_slow_after(OUTCOME_LIMITED, since=old), '<span class="st warn">Slow'),
            (
                _slow_after(OUTCOME_WEEKLY_GUARDED, since=old),
                '<span class="st warn">Guarded',
            ),
        ):
            with self.subTest(chip=chip):
                self.assertIn(chip, self._page(target))

    def test_a_signed_out_pause_stays_a_pause_however_slow(self) -> None:
        target = _slow_after(OUTCOME_SIGNED_OUT, since=FIXED_NOW - _HOUR, failures=12)
        self.assertFalse(is_tick_failed(target, FIXED_NOW))
        self.assertTrue(self._health(target).startswith("paused (signed out"))

    def test_twelve_slow_reads_fail_even_a_weekly_pause(self) -> None:
        # The notification is sent at this count, and status must not contradict it.
        target = _slow_after(OUTCOME_WEEKLY_GUARDED, failures=12)
        self.assertEqual(self._health(target), "failing (12 pings in a row)")
        self.assertIn('<span class="st bad">Failing', self._page(target))


class StreakEndTest(unittest.TestCase):
    """A run ended by a guarded read or an open window, with no ping sent."""

    def _guard(self, before: TargetState) -> TargetState:
        """*before* after a read at the weekly floor."""
        return apply_weekly_guard(
            before,
            checked_at=FIXED_NOW,
            five_hour_remaining=1.0,
            weekly_remaining=0.1,
            weekly_resets_at=None,
        )

    def test_a_guarded_read_is_an_answer_so_it_ends_the_run(self) -> None:
        guarded = self._guard(_slow_after(OUTCOME_TIMED_OUT, failures=11))
        self.assertEqual((guarded.consecutive_failures, guarded.slow_since), (0, None))

    def test_only_a_ping_that_got_through_is_announced_as_one(self) -> None:
        failing = _slow_after(OUTCOME_FAILED, failures=12)
        signed_out = replace(failing, last_outcome=OUTCOME_SIGNED_OUT)
        good = replace(EMPTY_TARGET_STATE, last_outcome=OUTCOME_OK)
        self.assertIsNone(alert_for_transition(failing, self._guard(failing), ""))
        for before in (failing, signed_out):
            for ping_at, through in ((None, False), (FIXED_NOW, True)):
                with self.subTest(before=before.last_outcome, through=through):
                    after = replace(good, last_ping_at=ping_at)
                    alert = alert_for_transition(before, after, "")
                    assert alert is not None
                    self.assertIs("a ping got through" in alert.message, through)
                    self.assertIs("window is open" in alert.message, not through)

    def test_a_run_counted_while_signed_out_still_alerts_afterwards(self) -> None:
        # The pause muted the twelfth try, so the first one after it owes the alert.
        before = _slow_after(OUTCOME_SIGNED_OUT, failures=12)
        after = apply_outcome(before, _FAILED, FIXED_NOW)
        alert = alert_for_transition(before, after, "offline")
        assert alert is not None
        self.assertIn("no ping has got through in 13 tries", alert.message)


class LastAnswerTickTest(unittest.TestCase):
    """Whole ticks, through the CLI."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.state_dir = (self.home / "state").resolve()
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _install_gemini(self) -> None:
        """Ping Gemini alone, with a weekly floor."""
        install_config(
            self.state_dir,
            enabled=("agy_gemini",),
            weekly_floors={"agy_gemini": _FLOOR},
        )

    def _tick(
        self,
        answers: dict[tuple[str, str], list[RunResult]],
        now: datetime = FIXED_NOW,
    ) -> tuple[int, list[str]]:
        """Run one tick; its exit code and the messages it notified with."""
        allow_notifications(self.state_dir)
        seams, runner, _out, _err = make_seams(self.home, answers, now=now)
        code = main(["--mode", "tick", "--state-dir", str(self.state_dir)], seams=seams)
        count = sum(1 for argv in runner.commands() if argv[0] == _NOTIFY[0])
        sent = [read_alert_notice(self.state_dir)["message"]] * count if count else []
        return code, sent

    def _target(self, target_id: str) -> TargetState:
        """*target_id*'s recorded state."""
        return load_state(self.state_dir).targets[target_id]

    def _log(self) -> str:
        """The whole log."""
        return (self.state_dir / LOG_FILENAME).read_text(encoding="utf-8")

    def test_a_timeout_after_a_failure_still_fails_the_tick(self) -> None:
        install_config(self.state_dir)
        for count, answer in enumerate((_OFFLINE, _TIMED_OUT, _OFFLINE), start=1):
            with self.subTest(count=count):
                self.assertEqual(
                    self._tick({_CLAUDE_PING: [answer]}), (EXIT_FAILED, [])
                )
                target = self._target("claude")
                self.assertEqual(target.last_outcome, OUTCOME_FAILED)
                self.assertEqual(target.consecutive_failures, count)

    def test_slow_reads_between_guarded_ones_never_notify_or_log_again(self) -> None:
        self._install_gemini()
        now = FIXED_NOW
        for _ in range(13):
            for answer in (_BELOW_FLOOR, _TIMED_OUT):
                self.assertEqual(self._tick({_AGY_READ: [answer]}, now), (EXIT_OK, []))
                now += 5 * _MINUTE
        target = self._target("agy_gemini")
        self.assertEqual(target.last_outcome, OUTCOME_WEEKLY_GUARDED)
        self.assertEqual(target.consecutive_failures, 1)
        self.assertEqual(self._log().count(" weekly_guarded "), 1)

    def test_a_guarded_read_that_ends_a_long_run_claims_no_ping(self) -> None:
        self._install_gemini()
        before = _slow_after(OUTCOME_TIMED_OUT, failures=12)
        save_state(self.state_dir, make_state(agy_gemini=before))
        self.assertEqual(self._tick({_AGY_READ: [_BELOW_FLOOR]}), (EXIT_OK, []))

    def test_an_open_window_that_ends_a_long_run_claims_no_ping(self) -> None:
        failing = _slow_after(OUTCOME_FAILED, failures=12)
        reported = record_manual_last_run(failing, FIXED_NOW - _MINUTE)
        for target_id, before, answers in (
            ("claude", reported, {}),
            ("agy_gemini", failing, {_AGY_READ: [_OPEN]}),
        ):
            with self.subTest(target_id):
                install_config(self.state_dir, enabled=(target_id,))
                save_state(self.state_dir, make_state(**{target_id: before}))
                code, (message,) = self._tick({**answers, _NOTIFY: [_SHOWN]})
                self.assertEqual(code, EXIT_OK)
                self.assertNotIn("a ping got through", message)
                self.assertIn("window is open", message)

    def test_a_ping_too_slow_once_the_quota_is_back_is_no_weekly_pause(self) -> None:
        self._install_gemini()
        guarded = replace(EMPTY_TARGET_STATE, last_outcome=OUTCOME_WEEKLY_GUARDED)
        save_state(self.state_dir, make_state(agy_gemini=guarded))
        answers = {_AGY_READ: [_ABOVE_FLOOR], _AGY_PING: [_TIMED_OUT]}
        self.assertEqual(self._tick(answers), (EXIT_OK, []))
        self.assertEqual(self._target("agy_gemini").last_outcome, OUTCOME_TIMED_OUT)

    def test_a_sign_in_check_that_is_not_slow_ends_a_slow_run(self) -> None:
        install_config(self.state_dir)
        before = _slow_after(OUTCOME_SIGNED_OUT, failures=3)
        # An error is no answer either: it counts, but it is not slowness.
        for answer, code, tries in (
            ((0, '{"loggedIn": false}', ""), EXIT_OK, 0),
            (_OFFLINE, EXIT_FAILED, 4),
        ):
            with self.subTest(code=code):
                save_state(self.state_dir, make_state(claude=before))
                self.assertEqual(self._tick({_CLAUDE_AUTH: [answer]}), (code, []))
                self.assertEqual(
                    self._target("claude"),
                    replace(before, consecutive_failures=tries, slow_since=None),
                )


if __name__ == "__main__":
    unittest.main()
