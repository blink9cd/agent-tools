"""A slow answer is not a broken one: how a timeout is told apart, recorded, and cleared."""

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
    make_seams,
    make_state,
)
from _fakes import (  # noqa: E402 - same bootstrap
    CLI_ERROR_RESULT,
    RunResult,
    ScriptedRunner,
    agy_usage_json,
    allow_notifications,
    stream,
)
from _usage_fakes import WEEKLY_LIMIT, make_usage  # noqa: E402 - same bootstrap
from agy_output import parse_agy_ping_output, parse_agy_usage_json  # noqa: E402 - same bootstrap
from claude_usage import read_claude_usage  # noqa: E402 - same bootstrap
import failure_alert as _failure_alert  # noqa: E402, F401 - puts desktop_notify on sys.path
import app_handoff  # noqa: E402 - failure_alert's bootstrap put it on sys.path
from ping_output import (  # noqa: E402 - same bootstrap
    OUTCOME_FAILED,
    OUTCOME_OK,
    OUTCOME_SIGNED_OUT,
    OUTCOME_TIMED_OUT,
    PingOutcome,
)
from ping_runner import probe_auth_status, run_ping  # noqa: E402 - same bootstrap
from state_store import (  # noqa: E402 - same bootstrap
    EMPTY_TARGET_STATE,
    LOG_FILENAME,
    PrimerState,
    StoreError,
    TargetState,
    load_state,
    parse_state,
    save_state,
)
from usage_record import (  # noqa: E402 - same bootstrap
    STATUS_FAILED,
    STATUS_SIGNED_OUT,
    STATUS_TIMED_OUT,
    failed_read,
    parse_usage,
    successful_read,
    usage_payload,
)
from usage_window_primer import EXIT_FAILED, EXIT_OK, main  # noqa: E402 - same bootstrap
from window_rules import apply_outcome, apply_weekly_guard  # noqa: E402 - same bootstrap

_MINUTE = timedelta(minutes=1)
_HOUR = timedelta(hours=1)
_LATER = FIXED_NOW + 5 * _MINUTE
_TIMED_OUT: RunResult = (124, "", "timed out after 120s")
_SHOWN: RunResult = (0, "", "")
_NOTIFY = (app_handoff.OPEN, app_handoff.OPEN_BACKGROUND)
_PING = (FAKE_CLAUDE, "-p")
_AUTH = (FAKE_CLAUDE, "auth")
_AGY_READ = (FAKE_AGY, "usage")
_SLOW = PingOutcome(OUTCOME_TIMED_OUT, None, "exit 124: timed out after 120s")
_OPEN_GEMINI: RunResult = (
    0,
    agy_usage_json(gemini_5h_rem=0.9, gemini_5h_reset="2026-01-01T17:00:00Z"),
    "",
)
_UNOPENED_GEMINI: RunResult = (0, agy_usage_json(), "")


def _claude_ping(result: RunResult) -> PingOutcome:
    """The outcome of one Claude ping that ended in *result*."""
    runner = ScriptedRunner({_PING: [result]})
    return run_ping(FAKE_CLAUDE, "haiku", "Say ok", Path("/fake"), runner=runner)


class TimeoutRecognitionTest(unittest.TestCase):
    """A timeout is the runner's own exit 124, never the wording beside it."""

    def test_a_claude_ping_is_timed_out_by_exit_code_alone(self) -> None:
        self.assertEqual(_claude_ping((124, "", "")).kind, OUTCOME_TIMED_OUT)
        worded = _claude_ping((1, "", "timed out after 120s"))
        self.assertEqual(worded.kind, OUTCOME_FAILED)

    def test_a_sign_out_the_cli_reported_before_the_kill_still_counts(self) -> None:
        for result in ((124, stream(CLI_ERROR_RESULT), ""), (124, "", "not logged in")):
            with self.subTest(result=result):
                self.assertEqual(_claude_ping(result).kind, OUTCOME_SIGNED_OUT)

    def test_an_agy_ping_and_read_are_timed_out_by_exit_code_alone(self) -> None:
        self.assertEqual(parse_agy_ping_output("", "", 124).kind, OUTCOME_TIMED_OUT)
        read = parse_agy_usage_json("", "", 124, now=FIXED_NOW)
        self.assertEqual(read.outcome, OUTCOME_TIMED_OUT)
        worded = "timed out after 120s"
        self.assertEqual(parse_agy_ping_output("", worded, 1).kind, OUTCOME_FAILED)
        failed = parse_agy_usage_json("", worded, 1, now=FIXED_NOW)
        self.assertEqual(failed.outcome, OUTCOME_FAILED)
        signed_out = parse_agy_usage_json("", "Not logged in", 124, now=FIXED_NOW)
        self.assertEqual(signed_out.outcome, OUTCOME_SIGNED_OUT)

    def test_an_auth_probe_says_whether_it_timed_out(self) -> None:
        for answer, timed_out in ((_TIMED_OUT, True), ((1, "", "timed out"), False)):
            with self.subTest(answer=answer):
                runner = ScriptedRunner({_AUTH: [answer]})
                probe = probe_auth_status(FAKE_CLAUDE, Path("/fake"), runner=runner)
                self.assertIs(probe.timed_out, timed_out)
                self.assertIsNone(probe.logged_in)

    def test_a_claude_read_is_timed_out_when_either_command_is(self) -> None:
        read = (FAKE_CLAUDE, "/usage")
        cases = (
            # A read that timed out asks nothing more of a CLI too busy to answer.
            ({read: [_TIMED_OUT]}, 1),
            ({read: [(0, "", "")], _AUTH: [_TIMED_OUT]}, 2),
        )
        for answers, calls in cases:
            with self.subTest(calls=calls):
                runner = ScriptedRunner(answers)
                status, limits = read_claude_usage(
                    FAKE_CLAUDE,
                    Path("/fake"),
                    now=FIXED_NOW,
                    runner=runner,
                    base_env={},
                )
                self.assertEqual((status, limits), (STATUS_TIMED_OUT, ()))
                self.assertEqual(len(runner.calls), calls)


class SlowSinceTest(unittest.TestCase):
    """``slow_since``: the first timeout of a run, for the pings and for the usage read."""

    def test_a_run_of_timeouts_counts_and_keeps_its_first_moment(self) -> None:
        opened = replace(EMPTY_TARGET_STATE, window_ends_at=FIXED_NOW - _HOUR)
        first = apply_outcome(opened, _SLOW, FIXED_NOW)
        second = apply_outcome(first, _SLOW, _LATER)
        self.assertEqual(second.last_outcome, OUTCOME_TIMED_OUT)
        self.assertEqual(second.consecutive_failures, 2)
        self.assertEqual(second.slow_since, FIXED_NOW)
        self.assertEqual(second.last_attempt_at, _LATER)
        self.assertEqual(second.window_ends_at, opened.window_ends_at)

    def test_every_other_result_clears_it(self) -> None:
        slow = apply_outcome(EMPTY_TARGET_STATE, _SLOW, FIXED_NOW)
        for kind in (OUTCOME_OK, OUTCOME_FAILED, OUTCOME_SIGNED_OUT):
            with self.subTest(kind=kind):
                after = apply_outcome(slow, PingOutcome(kind, None, ""), _LATER)
                self.assertIsNone(after.slow_since)
        guarded = apply_weekly_guard(
            slow,
            checked_at=_LATER,
            five_hour_remaining=1.0,
            weekly_remaining=0.1,
            weekly_resets_at=None,
        )
        self.assertIsNone(guarded.slow_since)

    def test_a_usage_read_keeps_its_own(self) -> None:
        good = make_usage(WEEKLY_LIMIT)
        first = failed_read(good, STATUS_TIMED_OUT, now=FIXED_NOW)
        second = failed_read(first, STATUS_TIMED_OUT, now=_LATER)
        self.assertEqual((second.slow_since, second.checked_at), (FIXED_NOW, _LATER))
        self.assertEqual((second.read_at, second.limits), (good.read_at, good.limits))
        never = failed_read(None, STATUS_TIMED_OUT, now=FIXED_NOW)
        self.assertEqual((never.slow_since, never.read_at), (FIXED_NOW, None))
        self.assertIsNone(failed_read(second, STATUS_FAILED, now=_LATER).slow_since)
        read = successful_read((WEEKLY_LIMIT,), now=_LATER, display_name=None)
        self.assertIsNone(read.slow_since)

    def test_a_slow_read_does_not_replace_a_sign_out(self) -> None:
        # Its old numbers may be another account's, so they must stay hidden.
        signed_out = make_usage(WEEKLY_LIMIT, status=STATUS_SIGNED_OUT)
        read = failed_read(signed_out, STATUS_TIMED_OUT, now=_LATER)
        self.assertEqual(
            read, replace(signed_out, checked_at=_LATER, slow_since=_LATER)
        )


class SlowStateFileTest(unittest.TestCase):
    """The two new fields in ``state.json``."""

    def test_both_round_trip(self) -> None:
        usage = make_usage(status=STATUS_TIMED_OUT, slow_since=FIXED_NOW)
        target = replace(
            EMPTY_TARGET_STATE,
            last_outcome=OUTCOME_TIMED_OUT,
            slow_since=FIXED_NOW,
            usage=usage,
        )
        state = make_state(claude=target)
        with tempfile.TemporaryDirectory() as tmp:
            save_state(Path(tmp), state)
            self.assertEqual(load_state(Path(tmp)), state)

    def test_a_file_without_them_loads(self) -> None:
        payload = usage_payload(make_usage(WEEKLY_LIMIT))
        assert payload is not None
        del payload["slow_since"]
        target = {"consecutive_failures": 0, "usage": payload}
        state = parse_state({"format": 2, "targets": {"claude": target}})
        self.assertIsNone(state.targets["claude"].slow_since)
        self.assertEqual(state.targets["claude"].usage, make_usage(WEEKLY_LIMIT))

    def test_malformed_ones_are_refused(self) -> None:
        payload = usage_payload(make_usage())
        assert payload is not None
        for bad in ("yesterday", 5, "2026-01-01T14:00:00"):
            with self.subTest(bad=bad):
                target = {"consecutive_failures": 0, "slow_since": bad}
                with self.assertRaises(StoreError):
                    parse_state({"format": 2, "targets": {"claude": target}})
                with self.assertRaises(StoreError):
                    parse_usage({**payload, "slow_since": bad}, "state.json")


class SlowTickTest(unittest.TestCase):
    """Whole ticks, through the CLI."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.state_dir = (self.home / "state").resolve()
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _tick(
        self,
        answers: dict[tuple[str, str], list[RunResult]],
        *,
        now: datetime = FIXED_NOW,
    ) -> tuple[int, list[str]]:
        """Run one tick; return its exit code and each command's executable."""
        seams, runner, _out, _err = make_seams(self.home, answers, now=now)
        argv = ["--mode", "tick", "--state-dir", str(self.state_dir)]
        return main(argv, seams=seams), [cmd[0] for cmd in runner.commands()]

    def _state(self) -> PrimerState:
        """The recorded state."""
        return load_state(self.state_dir)

    def _slow(self, failures: int, since: datetime = FIXED_NOW) -> TargetState:
        """A target *failures* timeouts into a run, its window over."""
        return replace(
            EMPTY_TARGET_STATE,
            window_ends_at=FIXED_NOW - _HOUR,
            last_outcome=OUTCOME_TIMED_OUT,
            consecutive_failures=failures,
            slow_since=since,
        )

    def test_a_timed_out_ping_is_logged_and_counted_but_not_a_failed_tick(self) -> None:
        install_config(self.state_dir)
        self.assertEqual(self._tick({_PING: [_TIMED_OUT]}), (EXIT_OK, [FAKE_CLAUDE]))
        target = self._state().targets["claude"]
        self.assertEqual(
            (target.last_outcome, target.consecutive_failures, target.slow_since),
            (OUTCOME_TIMED_OUT, 1, FIXED_NOW),
        )
        log = (self.state_dir / LOG_FILENAME).read_text(encoding="utf-8")
        self.assertIn(" claude timed_out window_ends_at=none exit 124: ", log)

    def test_an_hour_of_timeouts_fails_the_tick(self) -> None:
        install_config(self.state_dir)
        for age, code in ((59 * _MINUTE, EXIT_OK), (_HOUR, EXIT_FAILED)):
            with self.subTest(age=age):
                state = make_state(claude=self._slow(3, FIXED_NOW - age))
                save_state(self.state_dir, state)
                self.assertEqual(self._tick({_PING: [_TIMED_OUT]})[0], code)

    def test_the_twelfth_timeout_notifies_and_fails_the_tick(self) -> None:
        install_config(self.state_dir)
        allow_notifications(self.state_dir)
        save_state(self.state_dir, make_state(claude=self._slow(11)))
        code, commands = self._tick({_PING: [_TIMED_OUT], _NOTIFY: [_SHOWN]})
        self.assertEqual(code, EXIT_FAILED)
        self.assertEqual(commands, [FAKE_CLAUDE, app_handoff.OPEN])

    def test_a_timed_out_agy_read_counts_for_the_ping_and_the_usage(self) -> None:
        install_config(
            self.state_dir, enabled=("agy_gemini",), show_usage=("agy_gemini",)
        )
        self.assertEqual(self._tick({_AGY_READ: [_TIMED_OUT]}), (EXIT_OK, [FAKE_AGY]))
        target = self._state().targets["agy_gemini"]
        assert target.usage is not None
        self.assertEqual(target.last_outcome, OUTCOME_TIMED_OUT)
        self.assertEqual(target.consecutive_failures, 1)
        self.assertEqual(target.usage.status, STATUS_TIMED_OUT)
        self.assertEqual(target.usage.slow_since, FIXED_NOW)

    def test_a_quiet_good_agy_tick_ends_the_run(self) -> None:
        install_config(self.state_dir, enabled=("agy_gemini",))
        estimated = replace(
            self._slow(3),
            window_ends_at=FIXED_NOW + _HOUR,
            window_end_source="estimated",
        )
        for name, before, answer in (
            ("the server reports the window", self._slow(3), _OPEN_GEMINI),
            ("the estimated window still runs", estimated, _UNOPENED_GEMINI),
        ):
            with self.subTest(name):
                save_state(self.state_dir, make_state(agy_gemini=before))
                self.assertEqual(
                    self._tick({_AGY_READ: [answer]}), (EXIT_OK, [FAKE_AGY])
                )
                self._assert_settled("agy_gemini")

    def test_a_quiet_claude_tick_ends_the_run(self) -> None:
        install_config(self.state_dir)
        before = replace(self._slow(3), window_ends_at=FIXED_NOW + _HOUR)
        save_state(self.state_dir, make_state(claude=before))
        self.assertEqual(self._tick({}), (EXIT_OK, []))
        self._assert_settled("claude")
        self.assertFalse((self.state_dir / LOG_FILENAME).exists())

    def _assert_settled(self, target_id: str) -> None:
        """*target_id*'s run of failures is over, and the file says so."""
        target = self._state().targets[target_id]
        self.assertEqual(
            (target.last_outcome, target.consecutive_failures, target.slow_since),
            (OUTCOME_OK, 0, None),
        )

    def test_a_quiet_tick_that_ends_a_long_run_reports_the_recovery(self) -> None:
        install_config(self.state_dir, enabled=("agy_gemini",))
        allow_notifications(self.state_dir)
        before = replace(
            self._slow(12),
            window_ends_at=FIXED_NOW + _HOUR,
            window_end_source="estimated",
        )
        save_state(self.state_dir, make_state(agy_gemini=before))
        answers = {_AGY_READ: [_UNOPENED_GEMINI], _NOTIFY: [_SHOWN]}
        self.assertEqual(self._tick(answers), (EXIT_OK, [FAKE_AGY, app_handoff.OPEN]))

    def test_a_quiet_claude_tick_asks_nothing_so_it_cannot_end_a_sign_out(self) -> None:
        install_config(self.state_dir)
        paused = replace(
            EMPTY_TARGET_STATE,
            window_ends_at=FIXED_NOW + _HOUR,
            last_outcome=OUTCOME_SIGNED_OUT,
            signed_out_since=FIXED_NOW - _HOUR,
        )
        save_state(self.state_dir, make_state(claude=paused))
        self.assertEqual(self._tick({}), (EXIT_OK, []))
        self.assertEqual(self._state().targets["claude"], paused)

    def test_a_timeout_while_signed_out_keeps_the_pause_quietly(self) -> None:
        paused = replace(
            EMPTY_TARGET_STATE,
            last_outcome=OUTCOME_SIGNED_OUT,
            signed_out_since=FIXED_NOW - _HOUR,
        )
        for target_id, command in (("claude", _AUTH), ("agy_gemini", _AGY_READ)):
            with self.subTest(target_id):
                install_config(self.state_dir, enabled=(target_id,))
                save_state(self.state_dir, make_state(**{target_id: paused}))
                self.assertEqual(
                    self._tick({command: [_TIMED_OUT]}), (EXIT_OK, [command[0]])
                )
                self.assertEqual(
                    self._state().targets[target_id],
                    replace(
                        paused,
                        last_attempt_at=FIXED_NOW,
                        consecutive_failures=1,
                        slow_since=FIXED_NOW,
                    ),
                )
                log = (self.state_dir / LOG_FILENAME).read_text(encoding="utf-8")
                self.assertIn(f" {target_id} signed_out window_ends_at=none ", log)


if __name__ == "__main__":
    unittest.main()
