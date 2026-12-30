"""Multi-target `--mode tick` integration tests: shared agy usage, act-confirm, guards."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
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
    RESET_AT,
    RESET_EPOCH,
    SUCCESS_RESULT,
    RunResult,
    agy_usage_json,
    allow_notifications,
    rate_limit_line,
    stream,
)
import failure_alert as _failure_alert  # noqa: E402, F401 - puts desktop_notify on sys.path
import app_handoff  # noqa: E402 - failure_alert's bootstrap put it on sys.path

_OPEN = app_handoff.OPEN
_OPEN_BG = app_handoff.OPEN_BACKGROUND
from state_store import (  # noqa: E402 - same bootstrap
    LOG_FILENAME,
    TargetState,
    load_state,
    save_config,
    save_state,
)
from status_html import STATUS_HTML_FILENAME  # noqa: E402 - same bootstrap
from usage_window_primer import EXIT_FAILED, EXIT_OK, EXIT_USAGE, main  # noqa: E402 - same bootstrap

_OK_STREAM = stream(rate_limit_line("allowed", RESET_EPOCH), SUCCESS_RESULT)
_GEMINI_RESET = datetime(2026, 1, 1, 18, 30, tzinfo=UTC)
_THIRD_PARTY_RESET = datetime(2026, 1, 1, 18, 45, tzinfo=UTC)
_WEEKLY_RESET = datetime(2026, 1, 8, 0, 0, tzinfo=UTC)


class MultiTargetTickTest(unittest.TestCase):
    """Multi-target orchestration: shared agy usage read, act-confirm, guard, isolation."""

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
        platform: str = "darwin",
    ) -> tuple[int, list[list[str]], str]:
        seams, runner, _out, err = make_seams(self.home, answers, platform=platform)
        code = main(
            ["--mode", "tick", "--state-dir", str(self.state_dir), *extra], seams=seams
        )
        return code, runner.commands(), err.getvalue()

    def test_shared_single_agy_usage_serves_both_open_agy_targets(self) -> None:
        install_config(self.state_dir, enabled=("agy_gemini", "agy_3p"))
        save_state(
            self.state_dir,
            make_state(
                agy_gemini=TargetState(
                    None,
                    None,
                    None,
                    FIXED_NOW - timedelta(minutes=5),
                    "failed",
                    3,
                    None,
                ),
            ),
        )
        usage = agy_usage_json(
            gemini_5h_rem=0.80,
            gemini_5h_reset=_GEMINI_RESET.isoformat(),
            gemini_weekly_rem=0.75,
            third_party_5h_rem=0.90,
            third_party_5h_reset=_THIRD_PARTY_RESET.isoformat(),
            third_party_weekly_rem=0.65,
        )
        code, commands, err = self._tick({(FAKE_AGY, "usage"): [(0, usage, "")]})
        self.assertEqual(code, EXIT_OK, err)
        # Exactly one shared `agy usage --json` call, zero `agy --print` calls.
        self.assertEqual(commands, [[FAKE_AGY, "usage", "--json"]])
        state = load_state(self.state_dir)
        gem = state.targets["agy_gemini"]
        self.assertEqual(gem.window_ends_at, _GEMINI_RESET)
        self.assertEqual(gem.window_end_source, "server")
        self.assertEqual(gem.consecutive_failures, 0)
        self.assertEqual(gem.last_outcome, "ok")
        self.assertEqual(gem.five_hour_remaining, 0.80)
        self.assertEqual(gem.weekly_remaining, 0.75)
        self.assertEqual(gem.weekly_resets_at, _WEEKLY_RESET)
        tp = state.targets["agy_3p"]
        self.assertEqual(tp.window_ends_at, _THIRD_PARTY_RESET)
        self.assertEqual(tp.five_hour_remaining, 0.90)
        self.assertEqual(tp.weekly_remaining, 0.65)
        self.assertTrue((self.state_dir / STATUS_HTML_FILENAME).is_file())

    def test_full_gemini_bucket_with_floating_reset_triggers_print_and_confirms(
        self,
    ) -> None:
        """A 100%-full gemini-5h bucket carrying a floating now+5h reset_time must prime."""
        install_config(self.state_dir, enabled=("agy_gemini",))
        floating_reset = FIXED_NOW + timedelta(hours=5)
        opened_reset = FIXED_NOW + timedelta(hours=5, seconds=3)
        initial_usage = agy_usage_json(
            gemini_5h_rem=1.0,
            gemini_5h_reset=floating_reset.isoformat(),
            gemini_weekly_rem=0.50,
        )
        confirm_usage = agy_usage_json(
            gemini_5h_rem=0.998,
            gemini_5h_reset=opened_reset.isoformat(),
            gemini_weekly_rem=0.50,
        )
        answers = {
            (FAKE_AGY, "usage"): [(0, initial_usage, ""), (0, confirm_usage, "")],
            (FAKE_AGY, "--print"): [(0, '{"result":"ok"}\n', "")],
        }
        code, commands, err = self._tick(answers)
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(
            [cmd[:2] for cmd in commands],
            [[FAKE_AGY, "usage"], [FAKE_AGY, "--print"], [FAKE_AGY, "usage"]],
        )
        gemini = load_state(self.state_dir).targets["agy_gemini"]
        self.assertEqual(gemini.window_ends_at, opened_reset)
        self.assertEqual(gemini.window_end_source, "server")
        self.assertEqual(gemini.last_ping_at, FIXED_NOW)
        self.assertEqual(gemini.five_hour_remaining, 0.998)

    def test_open_gemini_skips_print_while_unopened_3p_acts_and_confirms(self) -> None:
        install_config(self.state_dir, enabled=("agy_gemini", "agy_3p"))
        initial_usage = agy_usage_json(
            gemini_5h_rem=0.82,
            gemini_5h_reset=_GEMINI_RESET.isoformat(),
            gemini_weekly_rem=0.70,
            third_party_5h_rem=1.0,
            third_party_5h_reset="1970-01-01T00:00:00Z",
            third_party_weekly_rem=0.92,
        )
        confirm_usage = agy_usage_json(
            gemini_5h_rem=0.82,
            gemini_5h_reset=_GEMINI_RESET.isoformat(),
            gemini_weekly_rem=0.70,
            third_party_5h_rem=0.98,
            third_party_5h_reset=_THIRD_PARTY_RESET.isoformat(),
            third_party_weekly_rem=0.91,
        )
        answers = {
            (FAKE_AGY, "usage"): [(0, initial_usage, ""), (0, confirm_usage, "")],
            (FAKE_AGY, "--print"): [(0, '{"result":"ok"}\n', "")],
        }
        code, commands, err = self._tick(answers)
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(
            [cmd[:2] for cmd in commands],
            [[FAKE_AGY, "usage"], [FAKE_AGY, "--print"], [FAKE_AGY, "usage"]],
        )
        state = load_state(self.state_dir)
        self.assertEqual(state.targets["agy_gemini"].window_ends_at, _GEMINI_RESET)
        tp = state.targets["agy_3p"]
        self.assertEqual(tp.window_ends_at, _THIRD_PARTY_RESET)
        self.assertEqual(tp.window_end_source, "server")
        self.assertEqual(tp.last_outcome, "ok")
        self.assertEqual(tp.last_ping_at, FIXED_NOW)
        # Confirmed quota fields preserved after apply_outcome.
        self.assertEqual(tp.five_hour_remaining, 0.98)
        self.assertEqual(tp.weekly_remaining, 0.91)
        self.assertEqual(tp.weekly_resets_at, _WEEKLY_RESET)

    def test_agy_act_confirm_falls_back_to_estimated_when_followup_fails(self) -> None:
        install_config(self.state_dir, enabled=("agy_3p",))
        initial_usage = agy_usage_json(
            third_party_5h_rem=1.0,
            third_party_5h_reset="1970-01-01T00:00:00Z",
            third_party_weekly_rem=0.88,
        )
        answers = {
            (FAKE_AGY, "usage"): [(0, initial_usage, ""), (1, "", "transient error")],
            (FAKE_AGY, "--print"): [(0, '{"result":"ok"}\n', "")],
        }
        code, _commands, err = self._tick(answers)
        self.assertEqual(code, EXIT_OK, err)
        tp = load_state(self.state_dir).targets["agy_3p"]
        self.assertEqual(tp.window_ends_at, FIXED_NOW + timedelta(hours=5))
        self.assertEqual(tp.window_end_source, "estimated")
        self.assertEqual(tp.five_hour_remaining, 1.0)
        self.assertEqual(tp.weekly_remaining, 0.88)

    def test_agy_act_confirm_falls_back_to_estimated_when_reset_not_updated_yet(
        self,
    ) -> None:
        install_config(self.state_dir, enabled=("agy_3p",))
        initial_usage = agy_usage_json(
            third_party_5h_rem=1.0,
            third_party_5h_reset="1970-01-01T00:00:00Z",
            third_party_weekly_rem=0.88,
        )
        stale_confirm = agy_usage_json(
            third_party_5h_rem=0.99,
            third_party_5h_reset="1970-01-01T00:00:00Z",
            third_party_weekly_rem=0.87,
        )
        answers = {
            (FAKE_AGY, "usage"): [(0, initial_usage, ""), (0, stale_confirm, "")],
            (FAKE_AGY, "--print"): [(0, '{"result":"ok"}\n', "")],
        }
        code, _commands, err = self._tick(answers)
        self.assertEqual(code, EXIT_OK, err)
        tp = load_state(self.state_dir).targets["agy_3p"]
        self.assertEqual(tp.window_ends_at, FIXED_NOW + timedelta(hours=5))
        self.assertEqual(tp.window_end_source, "estimated")
        self.assertEqual(tp.five_hour_remaining, 0.99)
        self.assertEqual(tp.weekly_remaining, 0.87)

    def test_weekly_floor_records_weekly_guarded_without_pinging(self) -> None:
        install_config(
            self.state_dir,
            enabled=("agy_gemini",),
            weekly_floors={"agy_gemini": 0.25},
        )
        save_state(
            self.state_dir,
            make_state(
                agy_gemini=TargetState(
                    None,
                    None,
                    None,
                    FIXED_NOW - timedelta(minutes=5),
                    "failed",
                    4,
                    None,
                )
            ),
        )
        usage = agy_usage_json(
            gemini_5h_rem=1.0,
            gemini_5h_reset="1970-01-01T00:00:00Z",
            gemini_weekly_rem=0.25,
        )
        code, commands, err = self._tick({(FAKE_AGY, "usage"): [(0, usage, "")]})
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(commands, [[FAKE_AGY, "usage", "--json"]])
        gem = load_state(self.state_dir).targets["agy_gemini"]
        self.assertEqual(gem.last_outcome, "weekly_guarded")
        self.assertEqual(gem.consecutive_failures, 0)
        self.assertEqual(gem.weekly_remaining, 0.25)
        self.assertIsNone(gem.window_ends_at)
        log = (self.state_dir / LOG_FILENAME).read_text(encoding="utf-8")
        self.assertIn("agy_gemini weekly_guarded", log)

    def test_continue_on_error_agy_gemini_failure_does_not_block_claude_or_3p(
        self,
    ) -> None:
        install_config(self.state_dir, enabled=("claude", "agy_gemini", "agy_3p"))
        initial_usage = agy_usage_json(
            gemini_5h_reset="1970-01-01T00:00:00Z",
            third_party_5h_reset="1970-01-01T00:00:00Z",
        )
        confirm_usage = agy_usage_json(
            gemini_5h_reset="1970-01-01T00:00:00Z",
            third_party_5h_rem=0.97,
            third_party_5h_reset=_THIRD_PARTY_RESET.isoformat(),
        )
        answers = {
            (FAKE_CLAUDE, "-p"): [(0, _OK_STREAM, "")],
            (FAKE_AGY, "usage"): [(0, initial_usage, ""), (0, confirm_usage, "")],
            (FAKE_AGY, "--print"): [
                (1, "", "gemini backend error"),
                (0, '{"result":"ok"}\n', ""),
            ],
        }
        code, _commands, _err = self._tick(answers)
        self.assertEqual(code, EXIT_FAILED)
        state = load_state(self.state_dir)
        self.assertEqual(state.targets["claude"].last_outcome, "ok")
        self.assertEqual(state.targets["claude"].window_ends_at, RESET_AT)
        self.assertEqual(state.targets["agy_gemini"].last_outcome, "failed")
        self.assertEqual(state.targets["agy_gemini"].consecutive_failures, 1)
        self.assertEqual(state.targets["agy_3p"].last_outcome, "ok")
        self.assertEqual(state.targets["agy_3p"].window_ends_at, _THIRD_PARTY_RESET)

    def test_tick_target_filter_runs_only_selected_enabled_target(self) -> None:
        install_config(self.state_dir, enabled=("claude", "agy_gemini"))
        usage = agy_usage_json(
            gemini_5h_rem=0.95, gemini_5h_reset=_GEMINI_RESET.isoformat()
        )
        code, commands, err = self._tick(
            {(FAKE_AGY, "usage"): [(0, usage, "")]}, "--target", "agy_gemini"
        )
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(commands, [[FAKE_AGY, "usage", "--json"]])
        state = load_state(self.state_dir)
        self.assertIsNone(state.targets["claude"].last_attempt_at)
        self.assertEqual(state.targets["agy_gemini"].window_ends_at, _GEMINI_RESET)

    def test_agy_usage_failure_and_signed_out_and_missing_bucket(self) -> None:
        install_config(self.state_dir, enabled=("agy_gemini", "agy_3p"))
        allow_notifications(self.state_dir)
        # 1. Signed out on agy usage -> both agy targets enter signed_out, exit 0.
        answers_so = {
            (FAKE_AGY, "usage"): [(1, "", "Not logged in")],
            (_OPEN, _OPEN_BG): [(0, "", "")],
        }
        code, commands, _err = self._tick(answers_so)
        self.assertEqual(code, EXIT_OK)
        state = load_state(self.state_dir)
        self.assertEqual(state.targets["agy_gemini"].last_outcome, "signed_out")
        self.assertEqual(state.targets["agy_3p"].last_outcome, "signed_out")
        self.assertEqual(len([c for c in commands if c[0] == _OPEN]), 2)

        # 2. Staying signed out writes no additional log lines.
        log_before = (self.state_dir / LOG_FILENAME).read_text(encoding="utf-8")
        code2, commands2, _err2 = self._tick(
            {(FAKE_AGY, "usage"): [(1, "", "Not logged in")]}
        )
        self.assertEqual(code2, EXIT_OK)
        self.assertEqual(commands2, [[FAKE_AGY, "usage", "--json"]])
        self.assertEqual(
            (self.state_dir / LOG_FILENAME).read_text(encoding="utf-8"), log_before
        )

        # 3. Hard failure on agy usage -> exits 1, increments consecutive_failures.
        code3, _commands3, _err3 = self._tick(
            {(FAKE_AGY, "usage"): [(1, "", "network unreachable")]}
        )
        self.assertEqual(code3, EXIT_FAILED)
        state3 = load_state(self.state_dir)
        self.assertEqual(state3.targets["agy_gemini"].consecutive_failures, 1)
        self.assertEqual(state3.targets["agy_3p"].consecutive_failures, 1)

        # 4. Valid JSON with empty groups (missing bucket) -> fails each target.
        empty_groups = '{"command": {"data": {"groups": []}}}\n'
        code4, _commands4, _err4 = self._tick(
            {(FAKE_AGY, "usage"): [(0, empty_groups, "")]}
        )
        self.assertEqual(code4, EXIT_FAILED)
        self.assertEqual(
            load_state(self.state_dir).targets["agy_gemini"].consecutive_failures, 2
        )

    def test_tick_refuses_enabled_target_missing_binary_path(self) -> None:
        cfg = make_config(enabled=("agy_gemini",), agy_path=None)
        save_config(self.state_dir, cfg)
        code, commands, err = self._tick({})
        self.assertEqual((code, commands), (EXIT_USAGE, []))
        self.assertIn("binary_path", err)

    def test_unchanged_open_agy_window_does_not_rewrite_state_or_status_html(
        self,
    ) -> None:
        install_config(self.state_dir, enabled=("agy_gemini",))
        initial = TargetState(
            window_ends_at=_GEMINI_RESET,
            window_end_source="server",
            last_ping_at=FIXED_NOW - timedelta(minutes=10),
            last_attempt_at=FIXED_NOW - timedelta(minutes=10),
            last_outcome="ok",
            consecutive_failures=0,
            signed_out_since=None,
            five_hour_remaining=0.80,
            weekly_remaining=0.75,
            weekly_resets_at=_WEEKLY_RESET,
        )
        save_state(self.state_dir, make_state(agy_gemini=initial))
        state_file = self.state_dir / "state.json"
        status_file = self.state_dir / STATUS_HTML_FILENAME
        before_mtime = state_file.stat().st_mtime_ns
        usage = agy_usage_json(
            gemini_5h_rem=0.80,
            gemini_5h_reset=_GEMINI_RESET.isoformat(),
            gemini_weekly_rem=0.75,
            gemini_weekly_reset=_WEEKLY_RESET.isoformat(),
        )
        code, commands, err = self._tick({(FAKE_AGY, "usage"): [(0, usage, "")]})
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(commands, [[FAKE_AGY, "usage", "--json"]])
        self.assertEqual(state_file.stat().st_mtime_ns, before_mtime)
        self.assertFalse(status_file.exists())

    def test_estimated_window_at_full_fraction_skips_repeat_print(self) -> None:
        """A recent priming ping whose follow-up stayed at 1.0 must not re-ping."""
        install_config(self.state_dir, enabled=("agy_gemini",))
        estimated_end = FIXED_NOW + timedelta(hours=4, minutes=55)
        initial = TargetState(
            window_ends_at=estimated_end,
            window_end_source="estimated",
            last_ping_at=FIXED_NOW - timedelta(minutes=5),
            last_attempt_at=FIXED_NOW - timedelta(minutes=5),
            last_outcome="ok",
            consecutive_failures=0,
            signed_out_since=None,
            five_hour_remaining=1.0,
            weekly_remaining=0.80,
            weekly_resets_at=_WEEKLY_RESET,
        )
        save_state(self.state_dir, make_state(agy_gemini=initial))
        usage = agy_usage_json(
            gemini_5h_rem=1.0,
            gemini_5h_reset=(FIXED_NOW + timedelta(hours=5)).isoformat(),
            gemini_weekly_rem=0.79,
            gemini_weekly_reset=_WEEKLY_RESET.isoformat(),
        )
        code, commands, err = self._tick({(FAKE_AGY, "usage"): [(0, usage, "")]})
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(commands, [[FAKE_AGY, "usage", "--json"]])
        gem = load_state(self.state_dir).targets["agy_gemini"]
        self.assertEqual(gem.window_ends_at, estimated_end)
        self.assertEqual(gem.window_end_source, "estimated")
        self.assertEqual(gem.weekly_remaining, 0.79)


if __name__ == "__main__":
    unittest.main()
