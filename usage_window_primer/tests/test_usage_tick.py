"""`--mode tick` reading usage: which targets, how often, and never touching the pings."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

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
    ERROR_RESULT,
    RESET_AT,
    RESET_EPOCH,
    SUCCESS_RESULT,
    RunResult,
    agy_usage_json,
    allow_notifications,
    rate_limit_line,
    read_alert_notice,
    stream,
)
from _usage_fakes import (  # noqa: E402 - same bootstrap
    FIVE_HOUR_LIMIT,
    SAMPLES,
    SCOPED_LIMIT,
    WEEKLY_LIMIT,
    make_usage,
)
import failure_alert as _failure_alert  # noqa: E402, F401 - puts desktop_notify on sys.path
import app_handoff  # noqa: E402 - failure_alert's bootstrap put it on sys.path
from state_store import (  # noqa: E402 - same bootstrap
    EMPTY_TARGET_STATE,
    LOG_FILENAME,
    STATE_FILENAME,
    TargetState,
    load_config,
    load_state,
    save_config,
    save_state,
)
from status_html import STATUS_HTML_FILENAME  # noqa: E402 - same bootstrap
from usage_record import UsageRecord  # noqa: E402 - same bootstrap
from usage_window_primer import EXIT_FAILED, EXIT_OK, main  # noqa: E402 - same bootstrap

_READ = (FAKE_CLAUDE, "/usage")
_PING = (FAKE_CLAUDE, "-p")
_AUTH = (FAKE_CLAUDE, "auth")
_AGY_READ = (FAKE_AGY, "usage")
_AGY_PING = (FAKE_AGY, "--print")
_READ_OK: RunResult = (
    0,
    (SAMPLES / "usage_output_ok.jsonl").read_text(encoding="utf-8"),
    "",
)
_READ_EMPTY: RunResult = (
    0,
    (SAMPLES / "usage_output_signed_out.jsonl").read_text(encoding="utf-8"),
    "",
)
_PING_OK: RunResult = (
    0,
    stream(rate_limit_line("allowed", RESET_EPOCH), SUCCESS_RESULT),
    "",
)
_LOGGED_OUT: RunResult = (1, '{"loggedIn": false}', "")
_LOGGED_IN: RunResult = (0, '{"loggedIn": true}', "")
_MODELS = "Models within this group: Claude Opus 5.5, Claude Sonnet 5.5"
_WEEKLY_RESET = datetime.fromisoformat("2026-01-08T00:00:00+00:00")


class UsageTickTest(unittest.TestCase):
    """Usage reads beside, and independent of, the pings."""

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
        *extra: str,
        now: datetime = FIXED_NOW,
        platform: str = "darwin",
    ) -> tuple[int, list[tuple[str, str]]]:
        """Run one tick; return its exit code and the first two words of each command."""
        seams, runner, _out, _err = make_seams(
            self.home, answers, now=now, platform=platform
        )
        argv = ["--mode", "tick", "--state-dir", str(self.state_dir), *extra]
        code = main(argv, seams=seams)
        words = [(cmd[0], cmd[1]) for cmd in runner.commands()]
        reads = [cmd[1:3] == ["-p", "/usage"] for cmd in runner.commands()]
        return code, [
            _READ if is_read else word
            for word, is_read in zip(words, reads, strict=True)
        ]

    def _target(self, target_id: str) -> TargetState:
        """The recorded state of *target_id*."""
        return load_state(self.state_dir).targets[target_id]

    def _usage(self, target_id: str) -> UsageRecord:
        """The recorded usage of *target_id*, which must be there."""
        usage = self._target(target_id).usage
        assert usage is not None
        return usage

    def _record_claude(self, usage: UsageRecord) -> None:
        """Record *usage* as the last Claude read."""
        state = make_state(claude=replace(EMPTY_TARGET_STATE, usage=usage))
        save_state(self.state_dir, state)

    def test_a_usage_only_target_is_read_and_never_pinged(self) -> None:
        install_config(self.state_dir, enabled=(), show_usage=("claude",))
        code, commands = self._tick({_READ: [_READ_OK]})
        self.assertEqual((code, commands), (EXIT_OK, [_READ]))
        target = self._target("claude")
        usage = make_usage(
            WEEKLY_LIMIT, SCOPED_LIMIT, read_at=FIXED_NOW, checked_at=FIXED_NOW
        )
        # Nothing but the usage changed: every ping field still reads as never pinged.
        self.assertEqual(target, replace(EMPTY_TARGET_STATE, usage=usage))
        self.assertFalse((self.state_dir / LOG_FILENAME).exists())
        self.assertTrue((self.state_dir / STATUS_HTML_FILENAME).is_file())

    def test_a_ping_only_target_is_pinged_and_never_read(self) -> None:
        install_config(self.state_dir, enabled=("claude",))
        code, commands = self._tick({_PING: [_PING_OK]})
        self.assertEqual((code, commands), (EXIT_OK, [_PING]))
        self.assertIsNone(self._target("claude").usage)

    def test_both_on_pings_and_reads(self) -> None:
        install_config(self.state_dir, enabled=("claude",), show_usage=("claude",))
        code, commands = self._tick({_PING: [_PING_OK], _READ: [_READ_OK]})
        self.assertEqual((code, commands), (EXIT_OK, [_PING, _READ]))
        target = self._target("claude")
        self.assertEqual((target.last_outcome, target.window_ends_at), ("ok", RESET_AT))
        self.assertEqual(self._usage("claude").limits, (WEEKLY_LIMIT, SCOPED_LIMIT))

    def test_a_ping_is_recorded_and_alerted_before_claude_usage_is_read(self) -> None:
        install_config(self.state_dir, enabled=("claude",), show_usage=("claude",))
        failed: RunResult = (1, stream(ERROR_RESULT), "")
        for name, answer in (("ok", _PING_OK), ("failed", failed)):
            with (
                self.subTest(ping=name),
                # The read being cut short, as when the agent is stopped partway.
                mock.patch(
                    "tick_runner.claude_usage_record", side_effect=KeyboardInterrupt
                ),
                mock.patch("tick_runner.notify_transition") as notify,
            ):
                (self.state_dir / STATE_FILENAME).unlink(missing_ok=True)
                (self.state_dir / LOG_FILENAME).unlink(missing_ok=True)
                with self.assertRaises(KeyboardInterrupt):
                    self._tick({_PING: [answer]})
                self.assertIsNotNone(self._target("claude").last_attempt_at)
                self.assertTrue((self.state_dir / LOG_FILENAME).is_file())
                # Called after every ping; it decides itself whether one is owed.
                notify.assert_called_once()

    def test_neither_on_does_nothing(self) -> None:
        install_config(self.state_dir, enabled=())
        self.assertEqual(self._tick({}), (EXIT_OK, []))
        self.assertFalse((self.state_dir / STATE_FILENAME).exists())

    def test_claude_is_read_every_fifteen_minutes_while_signed_in(self) -> None:
        install_config(self.state_dir, enabled=(), show_usage=("claude",))
        for status in ("ok", "failed"):
            for minutes, due in (
                (5, False),
                (13, False),
                (14, True),
                (20, True),
                (-9, True),
            ):
                with self.subTest(status=status, minutes=minutes):
                    checked_at = FIXED_NOW - timedelta(minutes=minutes)
                    self._record_claude(
                        make_usage(status=status, checked_at=checked_at)
                    )
                    _code, commands = self._tick({_READ: [_READ_OK]})
                    self.assertEqual(commands, [_READ] if due else [])

    def test_a_signed_out_claude_is_read_every_tick(self) -> None:
        install_config(self.state_dir, enabled=(), show_usage=("claude",))
        self._record_claude(
            make_usage(status="signed_out", checked_at=FIXED_NOW - timedelta(minutes=5))
        )
        _code, commands = self._tick({_READ: [_READ_OK]})
        self.assertEqual(commands, [_READ])
        self.assertEqual(self._usage("claude").status, "ok")

    def test_a_signed_out_read_is_recorded_and_alerts_no_one(self) -> None:
        install_config(self.state_dir, enabled=(), show_usage=("claude",))
        old = make_usage(WEEKLY_LIMIT, checked_at=FIXED_NOW - timedelta(hours=1))
        self._record_claude(old)
        code, commands = self._tick({_READ: [_READ_EMPTY], _AUTH: [_LOGGED_OUT]})
        self.assertEqual((code, commands), (EXIT_OK, [_READ, _AUTH]))
        self.assertEqual(
            self._usage("claude"),
            replace(old, status="signed_out", checked_at=FIXED_NOW),
        )
        self.assertIsNone(self._target("claude").last_outcome)

    def test_a_failed_read_leaves_the_pings_and_the_exit_code_alone(self) -> None:
        install_config(
            self.state_dir,
            enabled=("claude", "agy_gemini"),
            show_usage=("claude", "agy_gemini"),
        )
        answers = {
            _PING: [_PING_OK],
            _READ: [(1, "", "crashed")],
            _AUTH: [_LOGGED_IN],
            _AGY_READ: [(0, agy_usage_json(gemini_5h_reset=None), "")],
            _AGY_PING: [(0, '{"result":"ok"}\n', "")],
        }
        code, _commands = self._tick(answers)
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(self._usage("claude").status, "failed")
        self.assertEqual(self._target("claude").last_outcome, "ok")
        self.assertEqual(self._target("claude").consecutive_failures, 0)
        self.assertEqual(self._target("agy_gemini").last_outcome, "ok")
        self.assertEqual(self._usage("agy_gemini").status, "ok")

    def test_a_good_read_never_repairs_a_failing_ping(self) -> None:
        install_config(self.state_dir, enabled=("claude",), show_usage=("claude",))
        code, _commands = self._tick(
            {_PING: [(1, stream(ERROR_RESULT), "")], _READ: [_READ_OK]}
        )
        self.assertEqual(code, EXIT_FAILED)
        self.assertEqual(self._target("claude").consecutive_failures, 1)
        self.assertEqual(self._usage("claude").status, "ok")

    def test_one_antigravity_read_fills_every_shown_target(self) -> None:
        install_config(self.state_dir, enabled=(), show_usage=("agy_gemini", "agy_3p"))
        text = agy_usage_json(
            gemini_5h_rem=0.9,
            gemini_5h_reset=FIVE_HOUR_LIMIT.resets_at.isoformat()
            if FIVE_HOUR_LIMIT.resets_at
            else None,
            gemini_weekly_rem=0.75,
            third_party_description=_MODELS,
        )
        code, commands = self._tick({_AGY_READ: [(0, text, "")]})
        self.assertEqual((code, commands), (EXIT_OK, [_AGY_READ]))
        gemini, third = self._usage("agy_gemini"), self._usage("agy_3p")
        self.assertEqual(
            gemini.limits,
            (
                FIVE_HOUR_LIMIT,
                replace(WEEKLY_LIMIT, remaining=0.75, resets_at=_WEEKLY_RESET),
            ),
        )
        self.assertIsNone(gemini.display_name)
        self.assertEqual(third.display_name, "Antigravity Claude")
        self.assertEqual(
            [(limit.label, limit.remaining, limit.resets_at) for limit in third.limits],
            [("5-hour", 1.0, None), ("Weekly", 0.9, _WEEKLY_RESET)],
        )
        self.assertIsNone(self._target("agy_gemini").last_outcome)

    def test_a_pinged_and_a_shown_target_share_one_read(self) -> None:
        install_config(self.state_dir, enabled=("agy_gemini",), show_usage=("agy_3p",))
        text = agy_usage_json(gemini_5h_rem=0.9, gemini_5h_reset="2026-01-01T17:00:00Z")
        code, commands = self._tick({_AGY_READ: [(0, text, "")]})
        self.assertEqual((code, commands), (EXIT_OK, [_AGY_READ]))
        self.assertIsNone(self._target("agy_gemini").usage)
        self.assertIsNone(self._target("agy_3p").last_outcome)
        self.assertEqual(self._usage("agy_3p").status, "ok")

    def test_an_unsuccessful_antigravity_read_keeps_the_last_good_one(self) -> None:
        install_config(self.state_dir, enabled=(), show_usage=("agy_3p",))
        old = make_usage(WEEKLY_LIMIT, display_name="Antigravity Claude")
        no_groups = json.dumps({"command": {"data": {"groups": []}}})
        no_numbers = agy_usage_json(
            third_party_5h_rem=None, third_party_weekly_rem=None
        )
        for answer, status in (
            ((1, "", "not logged in"), "signed_out"),
            ((1, "", "offline"), "failed"),
            ((0, no_groups, ""), "failed"),
            ((0, no_numbers, ""), "failed"),
        ):
            with self.subTest(answer=answer[2] or answer[1][:40]):
                state = make_state(agy_3p=replace(EMPTY_TARGET_STATE, usage=old))
                save_state(self.state_dir, state)
                code, _commands = self._tick({_AGY_READ: [answer]})
                self.assertEqual(code, EXIT_OK)
                self.assertEqual(
                    self._usage("agy_3p"),
                    replace(old, status=status, checked_at=FIXED_NOW),
                )

    def test_usage_is_read_before_the_start_but_nothing_is_pinged(self) -> None:
        install_config(
            self.state_dir,
            start=FIXED_NOW + timedelta(hours=1),
            enabled=("claude", "agy_gemini"),
            show_usage=("claude",),
        )
        code, commands = self._tick({_READ: [_READ_OK]})
        self.assertEqual((code, commands), (EXIT_OK, [_READ]))

    def test_only_a_selected_target_is_read(self) -> None:
        install_config(self.state_dir, enabled=(), show_usage=("claude", "agy_3p"))
        _code, commands = self._tick({_READ: [_READ_OK]}, "--target", "claude")
        self.assertEqual(commands, [_READ])

    def test_a_recorded_ping_output_reads_no_live_claude_usage(self) -> None:
        install_config(self.state_dir, enabled=("claude",), show_usage=("claude",))
        sample = SAMPLES / "ping_output_ok.jsonl"
        _code, commands = self._tick({}, "--ping-output-file", str(sample))
        self.assertEqual(commands, [])

    def test_a_shown_target_without_a_usable_cli_fails_alone(self) -> None:
        install_config(
            self.state_dir, enabled=("claude",), show_usage=("claude", "agy_3p")
        )
        config = load_config(self.state_dir)
        assert config is not None
        for path, platform in ((None, "darwin"), (r"C:\bin\agy.cmd", "win32")):
            with self.subTest(path=path):
                broken = replace(config.targets["agy_3p"], binary_path=path)
                targets = {**config.targets, "agy_3p": broken}
                save_config(self.state_dir, replace(config, targets=targets))
                save_state(self.state_dir, make_state())
                code, commands = self._tick(
                    {_PING: [_PING_OK], _READ: [_READ_OK]}, platform=platform
                )
                self.assertEqual((code, commands), (EXIT_OK, [_PING, _READ]))
                self.assertEqual(self._usage("agy_3p").status, "failed")

    def test_a_shown_claude_without_a_recorded_cli_is_failed(self) -> None:
        install_config(
            self.state_dir, enabled=(), show_usage=("claude",), claude_path=None
        )
        self.assertEqual(self._tick({}), (EXIT_OK, []))
        self.assertEqual(self._usage("claude").status, "failed")

    def test_an_alert_uses_the_name_the_same_tick_read(self) -> None:
        install_config(self.state_dir, enabled=("agy_3p",), show_usage=("agy_3p",))
        allow_notifications(self.state_dir)
        failing = replace(
            EMPTY_TARGET_STATE, last_outcome="failed", consecutive_failures=11
        )
        save_state(self.state_dir, make_state(agy_3p=failing))
        text = agy_usage_json(third_party_description=_MODELS)
        seams, runner, _out, _err = make_seams(
            self.home,
            {
                _AGY_READ: [(0, text, "")],
                _AGY_PING: [(1, "", "offline")],
                (app_handoff.OPEN, app_handoff.OPEN_BACKGROUND): [(0, "", "")],
            },
        )
        argv = ["--mode", "tick", "--state-dir", str(self.state_dir)]
        self.assertEqual(main(argv, seams=seams), EXIT_FAILED)
        self.assertEqual(
            runner.commands()[-1],
            [
                app_handoff.OPEN,
                app_handoff.OPEN_BACKGROUND,
                "usage-window-primer://alert",
            ],
        )
        self.assertEqual(
            read_alert_notice(self.state_dir)["title"],
            "Antigravity Claude usage window primer is failing",
        )
        log = (self.state_dir / LOG_FILENAME).read_text(encoding="utf-8")
        self.assertIn(" agy_3p failed ", log)


if __name__ == "__main__":
    unittest.main()
