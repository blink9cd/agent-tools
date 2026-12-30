"""A confirmed sign-in, or a quota read above the floor, ends the pause it answers."""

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
    CLI_ERROR_RESULT,
    RESET_EPOCH,
    SUCCESS_RESULT,
    RunResult,
    agy_usage_json,
    allow_notifications,
    rate_limit_line,
    read_alert_notice,
    stream,
)
import failure_alert as _failure_alert  # noqa: E402, F401 - puts desktop_notify on sys.path
import app_handoff  # noqa: E402 - failure_alert's bootstrap put it on sys.path
from ping_output import (  # noqa: E402 - same bootstrap
    OUTCOME_OK,
    OUTCOME_SIGNED_OUT,
    OUTCOME_TIMED_OUT,
)
from state_store import (  # noqa: E402 - same bootstrap
    EMPTY_TARGET_STATE,
    TargetState,
    load_state,
    save_state,
)
from status_html import render_status_html  # noqa: E402 - same bootstrap
from tick_lock import tick_lock  # noqa: E402 - same bootstrap
from usage_window_primer import EXIT_FAILED, EXIT_OK, main  # noqa: E402 - same bootstrap
from window_rules import OUTCOME_WEEKLY_GUARDED  # noqa: E402 - same bootstrap

_HOUR = timedelta(hours=1)
_POLL = timedelta(minutes=5)
_PING = (FAKE_CLAUDE, "-p")
_AUTH = (FAKE_CLAUDE, "auth")
_AGY_READ = (FAKE_AGY, "usage")
_AGY_PING = (FAKE_AGY, "--print")
_NOTIFY = (app_handoff.OPEN, app_handoff.OPEN_BACKGROUND)
_TIMED_OUT: RunResult = (124, "", "timed out after 120s")
_SHOWN: RunResult = (0, "", "")
_SIGNED_IN: RunResult = (0, '{"loggedIn": true}', "")
_CLAUDE_OK: RunResult = (
    0,
    stream(rate_limit_line("allowed", RESET_EPOCH), SUCCESS_RESULT),
    "",
)
_AGY_GOOD: RunResult = (0, agy_usage_json(), "")
_SIGN_IN_ANSWER = {"claude": (_AUTH, _SIGNED_IN), "agy_gemini": (_AGY_READ, _AGY_GOOD)}
_PING_COMMAND = {"claude": _PING, "agy_gemini": _AGY_PING}
_PING_OK: dict[str, RunResult] = {"claude": _CLAUDE_OK, "agy_gemini": (0, "{}", "")}


def _paused(outcome: str = OUTCOME_SIGNED_OUT, tries: int = 11) -> TargetState:
    """A target paused for *outcome*, its checks slow *tries* times since."""
    return replace(
        EMPTY_TARGET_STATE,
        last_outcome=outcome,
        signed_out_since=FIXED_NOW - 3 * _HOUR,
        consecutive_failures=tries,
        slow_since=FIXED_NOW - 2 * _HOUR,
        last_attempt_at=FIXED_NOW - _POLL,
    )


class _TickCase(unittest.TestCase):
    """A private state directory, and one tick at a time in it."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.state_dir = (self.home / "state").resolve()
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _start(self, target_id: str, before: TargetState, floor: float = 0.0) -> None:
        """Ping *target_id* alone, from *before*."""
        install_config(
            self.state_dir, enabled=(target_id,), weekly_floors={target_id: floor}
        )
        save_state(self.state_dir, make_state(**{target_id: before}))

    def _tick(
        self,
        answers: dict[tuple[str, str], list[RunResult]],
        now: datetime = FIXED_NOW,
    ) -> tuple[int, list[str]]:
        """Run one tick; its exit code and the messages it notified with."""
        allow_notifications(self.state_dir)
        seams, runner, _out, _err = make_seams(
            self.home, {**answers, _NOTIFY: [_SHOWN]}, now=now
        )
        code = main(["--mode", "tick", "--state-dir", str(self.state_dir)], seams=seams)
        count = sum(1 for argv in runner.commands() if argv[0] == app_handoff.OPEN)
        return code, (
            [read_alert_notice(self.state_dir)["message"]] * count if count else []
        )

    def _target(self, target_id: str) -> TargetState:
        """*target_id*'s recorded state."""
        return load_state(self.state_dir).targets[target_id]


class ConfirmedSignInTest(_TickCase):
    """The sign-in check said yes, whatever the ping after it does."""

    def test_a_slow_first_ping_is_slow_not_signed_out(self) -> None:
        for target_id, (command, answer) in _SIGN_IN_ANSWER.items():
            with self.subTest(target_id):
                self._start(target_id, _paused())
                answers = {command: [answer], _PING_COMMAND[target_id]: [_TIMED_OUT]}
                code, sent = self._tick(answers)
                after = self._target(target_id)
                self.assertEqual(
                    (after.last_outcome, after.signed_out_since),
                    (OUTCOME_TIMED_OUT, None),
                )
                self.assertEqual(
                    (after.consecutive_failures, after.slow_since), (1, FIXED_NOW)
                )
                self.assertEqual(code, EXIT_OK)
                (message,) = sent
                self.assertIn("is signed in", message)
                self.assertIn("first ping is slow", message)
                self.assertNotIn("got through", message)

    def test_resumed_is_sent_once_and_twelve_slow_pings_still_alert(self) -> None:
        for target_id, (command, answer) in _SIGN_IN_ANSWER.items():
            with self.subTest(target_id):
                self._start(target_id, _paused())
                answers = {command: [answer], _PING_COMMAND[target_id]: [_TIMED_OUT]}
                sent = [
                    self._tick(answers, FIXED_NOW + index * _POLL)[1]
                    for index in range(12)
                ]
                self.assertEqual(
                    [len(messages) for messages in sent], [1, *[0] * 10, 1]
                )
                self.assertIn("in 12 tries", sent[-1][0])

    def test_a_ping_that_gets_through_later_is_not_a_second_resume(self) -> None:
        for target_id, (command, answer) in _SIGN_IN_ANSWER.items():
            with self.subTest(target_id):
                self._start(target_id, _paused())
                ping = _PING_COMMAND[target_id]
                self.assertEqual(
                    len(self._tick({command: [answer], ping: [_TIMED_OUT]})[1]), 1
                )
                through = {command: [answer], ping: [_PING_OK[target_id]]}
                self.assertEqual(self._tick(through, FIXED_NOW + _POLL), (EXIT_OK, []))

    def test_a_ping_that_finds_it_signed_out_after_all_keeps_the_pause(self) -> None:
        before = _paused()
        self._start("claude", before)
        refused: RunResult = (1, stream(CLI_ERROR_RESULT), "")
        self.assertEqual(
            self._tick({_AUTH: [_SIGNED_IN], _PING: [refused]}), (EXIT_OK, [])
        )
        after = self._target("claude")
        self.assertEqual(after.last_outcome, OUTCOME_SIGNED_OUT)
        self.assertEqual(after.signed_out_since, before.signed_out_since)

    def test_a_first_ping_that_fails_starts_a_count_of_its_own(self) -> None:
        # The tries during a sign-out were never announced, so nothing is over but it.
        self._start("claude", _paused(tries=12))
        offline: RunResult = (1, "", "offline")
        self.assertEqual(
            self._tick({_AUTH: [_SIGNED_IN], _PING: [offline]}), (EXIT_FAILED, [])
        )
        self.assertEqual(self._target("claude").consecutive_failures, 1)

    def test_a_good_read_in_an_estimated_window_ends_the_pause(self) -> None:
        before = replace(
            _paused(),
            window_ends_at=FIXED_NOW + _HOUR,
            window_end_source="estimated",
        )
        self._start("agy_gemini", before)
        code, (message,) = self._tick({_AGY_READ: [_AGY_GOOD]})
        after = self._target("agy_gemini")
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(
            (after.last_outcome, after.signed_out_since, after.slow_since),
            (OUTCOME_OK, None, None),
        )
        self.assertEqual(after.consecutive_failures, 0)
        self.assertIn("is signed in and its window is open", message)


class QuotaBackTest(_TickCase):
    """The weekly quota is back above the floor, and the ping after that is slow."""

    def _resume(self, tries: int) -> list[str]:
        """The messages of the tick that finds the quota back, *tries* slow reads in."""
        before = replace(_paused(OUTCOME_WEEKLY_GUARDED, tries), signed_out_since=None)
        self._start("agy_gemini", before, floor=0.2)
        code, sent = self._tick({_AGY_READ: [_AGY_GOOD], _AGY_PING: [_TIMED_OUT]})
        self.assertEqual(code, EXIT_OK)
        after = self._target("agy_gemini")
        self.assertEqual(
            (after.last_outcome, after.consecutive_failures, after.slow_since),
            (OUTCOME_TIMED_OUT, 1, FIXED_NOW),
        )
        return sent

    def test_the_slow_reads_before_it_are_not_counted_on(self) -> None:
        self.assertEqual(self._resume(11), [])

    def test_a_streak_that_was_announced_is_announced_as_over(self) -> None:
        (message,) = self._resume(12)
        self.assertIn("can be read again after 12 tries", message)
        self.assertNotIn("a ping got through", message)


class FailedSignInCheckTest(_TickCase):
    """A sign-in check that errored fails its tick, and a skipped one after it."""

    def _skip(self) -> int:
        """The exit code of a scheduled tick skipped while another one runs."""
        seams, _runner, _out, _err = make_seams(self.home, {})
        with tick_lock(self.state_dir) as held:
            self.assertTrue(held)
            return main(
                ["--mode", "tick", "--state-dir", str(self.state_dir)], seams=seams
            )

    def test_a_skipped_tick_repeats_the_verdict_of_the_check_before_it(self) -> None:
        for answer, code in (
            ((1, "not json", "broken"), EXIT_FAILED),
            ((0, '{"loggedIn": false}', ""), EXIT_OK),
            (_TIMED_OUT, EXIT_OK),
        ):
            with self.subTest(answer=answer):
                self._start("claude", replace(_paused(tries=0), slow_since=None))
                self.assertEqual(self._tick({_AUTH: [answer]}), (code, []))
                self.assertEqual(self._skip(), code)


class SlowWeeklyPausePageTest(unittest.TestCase):
    """`status.html` for a weekly pause whose checks have been slow for an hour."""

    def _page(self, since: datetime) -> str:
        """The page for a weekly pause slow since *since*."""
        target = replace(
            _paused(OUTCOME_WEEKLY_GUARDED, 3), signed_out_since=None, slow_since=since
        )
        return render_status_html(
            make_config(enabled=("agy_gemini",)),
            make_state(agy_gemini=target),
            [],
            now=FIXED_NOW,
            state_dir_label="~/fake",
        )

    def test_it_says_slow_beside_guarded_once_an_hour_has_passed(self) -> None:
        quiet = self._page(FIXED_NOW - _HOUR + timedelta(minutes=1))
        self.assertIn('<span class="st warn">Guarded</span>', quiet)
        self.assertNotIn("slow", quiet.split("</style>")[-1].lower())
        overdue = self._page(FIXED_NOW - _HOUR)
        self.assertIn('<span class="st warn">Guarded, slow</span>', overdue)
        self.assertIn("Weekly quota floor reached, slow to answer", overdue)


if __name__ == "__main__":
    unittest.main()
