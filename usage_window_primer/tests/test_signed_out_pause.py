"""Signed-out pause: classification, auth probe, state, alerts, status, and tick."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT))
sys.path.insert(0, str(_TOOL_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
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
    ScriptedRunner,
    allow_notifications,
    rate_limit_line,
    stream,
)
from failure_alert import alert_for_transition  # noqa: E402 - same bootstrap
from app_handoff import OPEN, OPEN_BACKGROUND  # noqa: E402 - failure_alert's bootstrap
from launch_agent import ID_COMMAND, LAUNCHCTL  # noqa: E402 - same bootstrap
from ping_output import (  # noqa: E402 - same bootstrap
    OUTCOME_FAILED,
    OUTCOME_LIMITED,
    OUTCOME_OK,
    OUTCOME_SIGNED_OUT,
    PingOutcome,
    is_auth_error,
    parse_auth_status_logged_in,
    parse_ping_output,
)
from ping_runner import (  # noqa: E402 - same bootstrap
    AUTH_STATUS_TIMEOUT_SECONDS,
    AuthProbeResult,
    build_auth_status_command,
    probe_auth_status,
    run_ping,
)
from state_store import (  # noqa: E402 - same bootstrap
    LOG_FILENAME,
    STATE_FILENAME,
    StoreError,
    TargetState,
    load_state,
    save_state,
)
from status_html import STATUS_HTML_FILENAME, render_status_html  # noqa: E402 - same bootstrap
from status_view import format_local  # noqa: E402 - same bootstrap
from usage_window_primer import EXIT_FAILED, EXIT_OK, main  # noqa: E402 - same bootstrap
from window_rules import apply_outcome  # noqa: E402 - same bootstrap

_HOUR = timedelta(hours=1)
_MINUTE = timedelta(minutes=1)
_OK_STREAM = stream(rate_limit_line("allowed", RESET_EPOCH), SUCCESS_RESULT)
_AUTH_ERROR_STREAM = stream(
    json.dumps(
        {
            "type": "result",
            "subtype": "success",
            "is_error": True,
            "result": (
                "Failed to authenticate: OAuth session expired "
                "and could not be refreshed"
            ),
        }
    )
)
_MODEL = "haiku"
_PROMPT = "Reply with the single word: ok"
_CONFIG = make_config()


def _paused_state(since: datetime | None) -> TargetState:
    return TargetState(None, None, None, since, OUTCOME_SIGNED_OUT, 0, since)


class AuthOutputParsingTest(unittest.TestCase):
    """Observed auth-failure classification and `claude auth status` JSON parsing."""

    def test_is_auth_error_matches_every_observed_wording_case_insensitively(
        self,
    ) -> None:
        wordings = (
            "Failed to authenticate: OAuth session expired",
            "FAILED TO AUTHENTICATE: OAUTH SESSION EXPIRED and could not be refreshed",
            "OAuth session expired",
            "Authentication Required by server",
            "User is NOT LOGGED IN",
        )
        for text in wordings:
            with self.subTest(text=text):
                self.assertTrue(is_auth_error(text))
        self.assertFalse(is_auth_error("network timeout"))
        self.assertFalse(is_auth_error(""))

    def test_parse_ping_output_classifies_auth_error_results_as_signed_out(
        self,
    ) -> None:
        outcome = parse_ping_output(_AUTH_ERROR_STREAM)
        self.assertEqual(outcome.kind, OUTCOME_SIGNED_OUT)
        self.assertIsNone(outcome.resets_at)
        self.assertIn("OAuth session expired", outcome.detail)

        exec_err = stream(
            json.dumps(
                {
                    "type": "result",
                    "subtype": "error_during_execution",
                    "is_error": True,
                    "result": "Not logged in. Run claude login.",
                }
            )
        )
        self.assertEqual(parse_ping_output(exec_err).kind, OUTCOME_SIGNED_OUT)

    def test_parse_auth_status_logged_in_handles_valid_and_unreadable_json(
        self,
    ) -> None:
        self.assertIs(parse_auth_status_logged_in('{"loggedIn": true}'), True)
        self.assertIs(parse_auth_status_logged_in('{"loggedIn": false}'), False)
        for bad in (
            "",
            "{broken",
            "[]",
            '{"loggedIn": "true"}',
            '{"loggedIn": 1}',
            '{"loggedIn": null}',
            "{}",
            "[" * 2000 + "]" * 2000,
        ):
            with self.subTest(bad=bad[:30]):
                self.assertIsNone(parse_auth_status_logged_in(bad))


class AuthRunnerAndProbeTest(unittest.TestCase):
    """`run_ping` auth preservation and `probe_auth_status` command/env/outcomes."""

    def test_run_ping_preserves_signed_out_on_nonzero_exit_and_checks_stderr(
        self,
    ) -> None:
        runner = ScriptedRunner({(FAKE_CLAUDE, "-p"): [(1, _AUTH_ERROR_STREAM, "")]})
        outcome = run_ping(
            FAKE_CLAUDE, _MODEL, _PROMPT, Path("/tmp"), runner=runner, base_env={}
        )
        self.assertEqual(outcome.kind, OUTCOME_SIGNED_OUT)
        self.assertIn("exit 1: CLI error:", outcome.detail)

        runner_stderr = ScriptedRunner(
            {(FAKE_CLAUDE, "-p"): [(1, "", "Error: authentication required\n")]}
        )
        outcome_stderr = run_ping(
            FAKE_CLAUDE,
            _MODEL,
            _PROMPT,
            Path("/tmp"),
            runner=runner_stderr,
            base_env={},
        )
        self.assertEqual(outcome_stderr.kind, OUTCOME_SIGNED_OUT)
        self.assertIn("authentication required", outcome_stderr.detail)

    def test_build_auth_status_command_and_probe_outcomes(self) -> None:
        self.assertEqual(
            build_auth_status_command(FAKE_CLAUDE), [FAKE_CLAUDE, "auth", "status"]
        )
        runner_true = ScriptedRunner(
            {(FAKE_CLAUDE, "auth"): [(0, '{"loggedIn": true}\n', "")]}
        )
        res_true = probe_auth_status(
            FAKE_CLAUDE,
            Path("/tmp"),
            runner=runner_true,
            base_env={"ANTHROPIC_API_KEY": "secret", "PATH": "/usr/bin"},
        )
        self.assertIs(res_true.logged_in, True)
        self.assertEqual(runner_true.calls[0].timeout, AUTH_STATUS_TIMEOUT_SECONDS)
        self.assertEqual(AUTH_STATUS_TIMEOUT_SECONDS, 120.0)
        assert runner_true.calls[0].env is not None
        self.assertNotIn("ANTHROPIC_API_KEY", runner_true.calls[0].env)

        runner_false = ScriptedRunner(
            {(FAKE_CLAUDE, "auth"): [(1, '{"loggedIn": false}\n', "")]}
        )
        self.assertIs(
            probe_auth_status(
                FAKE_CLAUDE, Path("/tmp"), runner=runner_false, base_env={}
            ).logged_in,
            False,
        )

        runner_bad = ScriptedRunner(
            {
                (FAKE_CLAUDE, "auth"): [
                    (1, '{"loggedIn": true}\n', "weird error"),
                    (124, "", "timed out after 120s"),
                ]
            }
        )
        res_bad1 = probe_auth_status(
            FAKE_CLAUDE, Path("/tmp"), runner=runner_bad, base_env={}
        )
        res_bad2 = probe_auth_status(
            FAKE_CLAUDE, Path("/tmp"), runner=runner_bad, base_env={}
        )
        self.assertIsInstance(res_bad1, AuthProbeResult)
        self.assertIsNone(res_bad1.logged_in)
        self.assertIsNone(res_bad2.logged_in)
        self.assertIn("timed out", res_bad2.detail)


class SignedOutStateAndRulesTest(unittest.TestCase):
    """`signed_out_since` persistence, backward compatibility, and `apply_outcome`."""

    def test_state_store_round_trips_and_defaults_signed_out_since(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            legacy = {
                "window_ends_at": None,
                "window_end_source": None,
                "last_ping_at": None,
                "last_outcome": "ok",
                "consecutive_failures": 0,
            }
            (state_dir / STATE_FILENAME).write_bytes(json.dumps(legacy).encode("utf-8"))
            self.assertIsNone(load_state(state_dir).targets["claude"].signed_out_since)

            saved = make_state(
                claude=TargetState(
                    FIXED_NOW + _HOUR,
                    "server",
                    FIXED_NOW - _HOUR,
                    FIXED_NOW,
                    OUTCOME_SIGNED_OUT,
                    0,
                    FIXED_NOW - _MINUTE,
                )
            )
            save_state(state_dir, saved)
            self.assertEqual(load_state(state_dir), saved)

            (state_dir / STATE_FILENAME).write_bytes(
                json.dumps({**legacy, "signed_out_since": "not-a-date"}).encode("utf-8")
            )
            with self.assertRaises(StoreError):
                load_state(state_dir)

    def test_apply_outcome_preserves_window_and_tracks_signed_out_since(self) -> None:
        prior = TargetState(
            FIXED_NOW - _HOUR,
            "server",
            FIXED_NOW - 6 * _HOUR,
            FIXED_NOW,
            "failed",
            14,
            None,
        )
        t1 = FIXED_NOW + _MINUTE
        t2 = FIXED_NOW + 2 * _MINUTE
        signed_out = PingOutcome(OUTCOME_SIGNED_OUT, None, "OAuth session expired")

        after1 = apply_outcome(prior, signed_out, t1)
        self.assertEqual(after1.window_ends_at, prior.window_ends_at)
        self.assertEqual(after1.window_end_source, prior.window_end_source)
        self.assertEqual(after1.last_ping_at, prior.last_ping_at)
        self.assertEqual(after1.last_outcome, OUTCOME_SIGNED_OUT)
        self.assertEqual(after1.consecutive_failures, 0)
        self.assertEqual(after1.last_attempt_at, t1)
        self.assertEqual(after1.signed_out_since, t1)

        after2 = apply_outcome(after1, signed_out, t2)
        self.assertEqual(after2.signed_out_since, t1)
        self.assertEqual(after2.last_attempt_at, t2)

        for kind in (OUTCOME_OK, OUTCOME_LIMITED):
            recovered = apply_outcome(after2, PingOutcome(kind, RESET_AT, kind), t2)
            self.assertIsNone(recovered.signed_out_since)
            self.assertEqual(recovered.consecutive_failures, 0)

        fail_state = apply_outcome(
            after2, PingOutcome(OUTCOME_FAILED, None, "network error"), t2
        )
        self.assertIsNone(fail_state.signed_out_since)
        self.assertEqual(fail_state.consecutive_failures, 1)


class SignedOutAlertTransitionTest(unittest.TestCase):
    """Paused/resumed notifications without duplicate streak alerts."""

    def test_entering_signed_out_alerts_once_even_from_failure_streak(self) -> None:
        streak = TargetState(None, None, None, FIXED_NOW, OUTCOME_FAILED, 15, None)
        paused = TargetState(
            None, None, None, FIXED_NOW, OUTCOME_SIGNED_OUT, 0, FIXED_NOW
        )
        alert = alert_for_transition(streak, paused, "OAuth expired")
        assert alert is not None
        self.assertIn("Usage window primer paused: Claude is signed out", alert.message)
        self.assertIsNone(alert_for_transition(paused, paused, ""))

    def test_recovering_from_signed_out_to_ok_or_limited_alerts_resumed(self) -> None:
        paused = TargetState(
            None, None, None, FIXED_NOW, OUTCOME_SIGNED_OUT, 0, FIXED_NOW
        )
        for kind in (OUTCOME_OK, OUTCOME_LIMITED):
            with self.subTest(kind=kind):
                recovered = TargetState(
                    RESET_AT, "server", FIXED_NOW, FIXED_NOW, kind, 0, None
                )
                alert = alert_for_transition(paused, recovered, "ok")
                assert alert is not None
                self.assertIn("Usage window primer resumed", alert.message)

        first_fail = TargetState(None, None, None, FIXED_NOW, OUTCOME_FAILED, 1, None)
        self.assertIsNone(alert_for_transition(paused, first_fail, "offline"))

        before = TargetState(None, None, None, FIXED_NOW, OUTCOME_FAILED, 11, None)
        at_limit = TargetState(None, None, None, FIXED_NOW, OUTCOME_FAILED, 12, None)
        streak_alert = alert_for_transition(before, at_limit, "offline")
        assert streak_alert is not None
        self.assertIn("in 12 tries", streak_alert.message)


class SignedOutTickStatusAndHtmlTest(unittest.TestCase):
    """End-to-end tick probing, `--mode status`, and `status.html` badge tone."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.state_dir = (self.home / "state").resolve()
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)
        allow_notifications(self.state_dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_tick_enters_signed_out_and_notifies_once(self) -> None:
        install_config(self.state_dir)
        seams, runner, _out, _err = make_seams(
            self.home,
            {
                (FAKE_CLAUDE, "-p"): [(1, _AUTH_ERROR_STREAM, "")],
                (OPEN, OPEN_BACKGROUND): [(0, "", "")],
            },
        )
        code = main(["--mode", "tick", "--state-dir", str(self.state_dir)], seams=seams)
        self.assertEqual(code, EXIT_OK)
        state = load_state(self.state_dir).targets["claude"]
        self.assertEqual(state.last_outcome, OUTCOME_SIGNED_OUT)
        self.assertEqual(state.signed_out_since, FIXED_NOW)
        self.assertEqual(state.consecutive_failures, 0)
        self.assertIn(
            " claude signed_out ",
            (self.state_dir / LOG_FILENAME).read_text(encoding="utf-8"),
        )
        self.assertTrue((self.state_dir / STATUS_HTML_FILENAME).is_file())
        self.assertEqual(runner.commands()[1][0], OPEN)

    def test_tick_while_signed_out_probes_and_stays_quiet_when_false(self) -> None:
        install_config(self.state_dir)
        since = FIXED_NOW - _HOUR
        save_state(self.state_dir, make_state(claude=_paused_state(since)))
        seams, runner, _out, _err = make_seams(
            self.home, {(FAKE_CLAUDE, "auth"): [(1, '{"loggedIn": false}\n', "")]}
        )
        code = main(["--mode", "tick", "--state-dir", str(self.state_dir)], seams=seams)
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(runner.commands(), [[FAKE_CLAUDE, "auth", "status"]])
        updated = load_state(self.state_dir).targets["claude"]
        self.assertEqual(
            (updated.last_attempt_at, updated.signed_out_since), (FIXED_NOW, since)
        )
        self.assertFalse((self.state_dir / LOG_FILENAME).exists())
        self.assertTrue((self.state_dir / STATUS_HTML_FILENAME).is_file())

    def test_tick_while_signed_out_recovers_when_probe_reports_true(self) -> None:
        install_config(self.state_dir)
        since = FIXED_NOW - _HOUR
        save_state(self.state_dir, make_state(claude=_paused_state(since)))
        seams, runner, _out, _err = make_seams(
            self.home,
            {
                (FAKE_CLAUDE, "auth"): [(0, '{"loggedIn": true}\n', "")],
                (FAKE_CLAUDE, "-p"): [(0, _OK_STREAM, "")],
                (OPEN, OPEN_BACKGROUND): [(0, "", "")],
            },
        )
        code = main(["--mode", "tick", "--state-dir", str(self.state_dir)], seams=seams)
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(
            [cmd[:2] for cmd in runner.commands()],
            [[FAKE_CLAUDE, "auth"], [FAKE_CLAUDE, "-p"], [OPEN, OPEN_BACKGROUND]],
        )
        recovered = load_state(self.state_dir).targets["claude"]
        self.assertEqual(recovered.last_outcome, OUTCOME_OK)
        self.assertIsNone(recovered.signed_out_since)
        self.assertEqual(recovered.window_ends_at, RESET_AT)

    def test_tick_while_signed_out_logs_probe_error_and_exits_failed(self) -> None:
        install_config(self.state_dir)
        since = FIXED_NOW - _HOUR
        save_state(self.state_dir, make_state(claude=_paused_state(since)))
        seams, runner, _out, _err = make_seams(
            self.home,
            {(FAKE_CLAUDE, "auth"): [(1, "not json", "auth\x1b[31m broken\n")]},
        )
        code = main(["--mode", "tick", "--state-dir", str(self.state_dir)], seams=seams)
        self.assertEqual(code, EXIT_FAILED)
        self.assertEqual(runner.commands(), [[FAKE_CLAUDE, "auth", "status"]])
        self.assertEqual(
            load_state(self.state_dir).targets["claude"].last_attempt_at, FIXED_NOW
        )
        log = (self.state_dir / LOG_FILENAME).read_text(encoding="utf-8")
        self.assertIn(" claude signed_out ", log)
        self.assertNotIn("\x1b", log)
        self.assertTrue((self.state_dir / STATUS_HTML_FILENAME).is_file())

    def test_tick_with_ping_output_file_bypasses_auth_probe(self) -> None:
        install_config(self.state_dir)
        since = FIXED_NOW - _HOUR
        save_state(self.state_dir, make_state(claude=_paused_state(since)))
        recording = self.home / "ok.jsonl"
        recording.write_bytes(_OK_STREAM.encode("utf-8"))
        seams, runner, _out, _err = make_seams(
            self.home, {(OPEN, OPEN_BACKGROUND): [(0, "", "")]}
        )
        code = main(
            [
                "--mode",
                "tick",
                "--state-dir",
                str(self.state_dir),
                "--ping-output-file",
                str(recording),
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_OK)
        self.assertEqual([cmd[0] for cmd in runner.commands()], [OPEN])
        self.assertEqual(
            load_state(self.state_dir).targets["claude"].last_outcome, OUTCOME_OK
        )

    def test_status_prints_paused_health_and_exits_1_when_signed_out(self) -> None:
        install_config(self.state_dir)
        since = datetime(2026, 1, 1, 11, 30, tzinfo=UTC)
        answers = {
            (ID_COMMAND, "-u"): [(0, "501\n", "")],
            (LAUNCHCTL, "print"): [(0, "", "")],
        }
        save_state(self.state_dir, make_state(claude=_paused_state(since)))
        seams, _runner, out, _err = make_seams(self.home, answers)
        code = main(
            ["--mode", "status", "--state-dir", str(self.state_dir)], seams=seams
        )
        self.assertEqual(code, EXIT_FAILED)
        self.assertIn(
            f"paused (signed out since {format_local(since)})", out.getvalue()
        )

        save_state(self.state_dir, make_state(claude=_paused_state(None)))
        seams2, _runner2, out2, _err2 = make_seams(self.home, answers)
        code2 = main(
            ["--mode", "status", "--state-dir", str(self.state_dir)], seams=seams2
        )
        self.assertEqual(code2, EXIT_FAILED)
        self.assertIn("paused (signed out since unknown)", out2.getvalue())
        self.assertIn("unknown (signed_out)", out2.getvalue())

    def test_status_html_marks_log_tab_attention_when_signed_out(self) -> None:
        state = make_state(claude=_paused_state(FIXED_NOW))
        html = render_status_html(
            _CONFIG,
            state,
            ["2026-01-01T12:00:00Z claude signed_out window_ends_at=none OAuth"],
            now=FIXED_NOW,
            state_dir_label="~/.usage_window_primer",
        )
        log_tab_start = html.index('for="t-log"')
        log_tab_end = html.index("</label>", log_tab_start)
        self.assertIn("att", html[log_tab_start:log_tab_end])


if __name__ == "__main__":
    unittest.main()
