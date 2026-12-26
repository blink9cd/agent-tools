"""The failure-streak alert: when it fires, what it says, and how it reaches `desktop_notify`.

Everything here but three tests is pure or runs against a `ScriptedRunner`. The argv
route tests run the real `osascript`, with a script that only returns its arguments, so
they show nothing on screen and change nothing on the host while proving that text
passed as argv arrives unaltered (the quoting layer the notification route relies on
not having), and that a dash-leading title is not taken for an option. They call
osascript by its absolute path, as the tool does, which a stand-in first on PATH cannot
answer, so `USAGE_WINDOW_PRIMER_OFFLINE=1` skips them for a run that must not reach the real one,
as in an export's proof. The compile
check runs the real `osacompile` on the shipped notification script into a temporary
directory: it compiles the script without running it, so a typo is
caught on every run, not only by the opt-in live test, and nothing is shown.
"""

from __future__ import annotations

import io
import os
import shutil
import sys
import tempfile
import unittest
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _fakes import Call, ScriptedRunner  # noqa: E402 - import follows the sys.path bootstrap above
import failure_alert  # noqa: E402 - same bootstrap
from failure_alert import (  # noqa: E402 - same bootstrap
    NOTIFY_TIMEOUT_SECONDS,
    Alert,
    alert_for,
    alert_for_transition,
    build_notify_command,
    is_failing,
    maybe_alert,
    notify_transition,
    send_alert,
)
import desktop_notify  # noqa: E402 - failure_alert's bootstrap put it on sys.path
from process_run import run_process  # noqa: E402 - same bootstrap
from state_store import EMPTY_TARGET_STATE, TargetState  # noqa: E402 - same bootstrap
from window_rules import OUTCOME_WEEKLY_GUARDED  # noqa: E402 - same bootstrap

_OSASCRIPT = desktop_notify.OSASCRIPT

_CLAUDE_FAILING_TITLE = "Claude usage window primer is failing"
_CLAUDE_RECOVERED_TITLE = "Claude usage window primer recovered"
_MESSAGE_MAX_CHARS = 200
_LONG_DETAIL_CHARS = 1000
_NOW = datetime(2026, 1, 1, 14, 0, tzinfo=UTC)
# Every character a quoting layer could mangle: a leading dash (an option to a parser
# that has not stopped), double quotes (AppleScript's string delimiter) and backslashes
# (its escape character).
_HOSTILE_TEXT = '-starts "quoted" \\ back\\slash'
# Built with chr() rather than typed as escapes: an editing tool can decode a typed escape
# into the raw character, and a raw lone surrogate cannot even be saved as UTF-8.
_NUL = chr(0)
_LONE_SURROGATE = chr(0xD800)
_OSASCRIPT_PATH = shutil.which(_OSASCRIPT)
#: Set to 1 to skip the live argv tests on a run that must not reach the real osascript:
#: an export's proof sets it, because the absolute path the tests call escapes the
#: stand-in it puts first on PATH. Read here rather than inferred, so the skip is the
#: suite's own rule.
_OFFLINE_ENV = "USAGE_WINDOW_PRIMER_OFFLINE"
_OSACOMPILE = "osacompile"
_OSACOMPILE_PATH = shutil.which(_OSACOMPILE)
_DISPLAY_LINE = "display notification (item 2 of argv) with title (item 1 of argv)"
# Generous for a compile that takes well under a second: the suite may run on a loaded host.
_COMPILE_TIMEOUT_SECONDS = 30.0


def _state(
    *,
    last_outcome: str | None = None,
    consecutive_failures: int = 0,
    signed_out_since: datetime | None = None,
) -> TargetState:
    return TargetState(
        window_ends_at=None,
        window_end_source=None,
        last_ping_at=None,
        last_attempt_at=_NOW,
        last_outcome=last_outcome,
        consecutive_failures=consecutive_failures,
        signed_out_since=signed_out_since,
    )


class AlertForTest(unittest.TestCase):
    """One alert as a streak starts and one as it clears, and nothing in between.

    The counts are literal, not derived from the threshold constant, so a changed
    threshold fails here instead of moving every expectation along with it.
    """

    def test_the_failure_that_reaches_the_threshold_alerts(self) -> None:
        self.assertEqual(
            alert_for(11, 12, "d"),
            Alert(
                _CLAUDE_FAILING_TITLE,
                "Claude: no ping has got through in 12 tries. Latest: d",
            ),
        )

    def test_target_display_names_appear_in_failing_and_recovery_alerts(self) -> None:
        cases = (
            ("claude", "Claude"),
            ("agy_gemini", "Gemini"),
            ("agy_3p", "Antigravity other models"),
            ("custom_target", "custom_target"),
        )
        for target_id, display in cases:
            with self.subTest(target_id=target_id):
                failing = alert_for(11, 12, "timeout", target_id=target_id)
                assert failing is not None
                self.assertIn(display, failing.title)
                self.assertIn(display, failing.message)
                recovered = alert_for(12, 0, "", target_id=target_id)
                assert recovered is not None
                self.assertIn(display, recovered.title)
                self.assertIn(display, recovered.message)

    def test_a_failure_past_the_threshold_does_not_alert_again(self) -> None:
        self.assertIsNone(alert_for(12, 13, "d"))

    def test_a_ping_that_ends_a_streak_alerts_recovery(self) -> None:
        self.assertEqual(
            alert_for(12, 0, ""),
            Alert(
                _CLAUDE_RECOVERED_TITLE,
                "Claude: a ping got through after 12 tries that did not.",
            ),
        )

    def test_a_ping_that_ends_a_short_run_of_failures_is_silent(self) -> None:
        self.assertIsNone(alert_for(11, 0, ""))

    def test_a_first_failure_is_silent(self) -> None:
        self.assertIsNone(alert_for(0, 1, "d"))

    def test_a_long_detail_is_cut_to_the_message_cap(self) -> None:
        alert = alert_for(11, 12, "x" * _LONG_DETAIL_CHARS)
        assert alert is not None
        self.assertEqual(len(alert.message), _MESSAGE_MAX_CHARS)

    def test_a_multi_line_detail_collapses_to_one_line(self) -> None:
        # The CLI's own error message can span lines; a notification shows one.
        alert = alert_for(11, 12, "line one\n\n  line two")
        assert alert is not None
        self.assertTrue(alert.message.endswith("Latest: line one line two"))

    def test_whitespace_collapses_before_the_cut(self) -> None:
        # Cut first, a run of blank lines would spend the cap and drop the text after it.
        alert = alert_for(11, 12, "first" + "\n" * _LONG_DETAIL_CHARS + "last")
        assert alert is not None
        self.assertTrue(alert.message.endswith("Latest: first last"))

    def test_a_nul_in_the_detail_never_reaches_the_message(self) -> None:
        # Popen refuses an argument holding a NUL, so the notification would never run.
        alert = alert_for(11, 12, f"a{_NUL}b")
        assert alert is not None
        self.assertNotIn(_NUL, alert.message)

    def test_a_lone_surrogate_in_the_detail_never_reaches_the_message(self) -> None:
        # A JSON escape can decode to a lone surrogate, which no argv can encode.
        alert = alert_for(11, 12, f"a{_LONE_SURROGATE}b")
        assert alert is not None
        self.assertNotIn(_LONE_SURROGATE, alert.message)


class AlertTransitionAndMaybeAlertTest(unittest.TestCase):
    """Per-target state transitions, `maybe_alert`, and `notify_transition`."""

    def test_signed_out_pause_and_resume_name_the_target(self) -> None:
        signed_out = _state(last_outcome="signed_out", signed_out_since=_NOW)
        ok_state = _state(last_outcome="ok")
        for target_id, display in (
            ("claude", "Claude"),
            ("agy_gemini", "Gemini"),
            ("agy_3p", "Antigravity other models"),
        ):
            with self.subTest(target_id=target_id):
                paused = alert_for_transition(
                    EMPTY_TARGET_STATE, signed_out, "expired", target_id=target_id
                )
                assert paused is not None
                self.assertIn(display, paused.title)
                self.assertIn(display, paused.message)
                self.assertIsNone(
                    alert_for_transition(
                        signed_out, signed_out, "still out", target_id=target_id
                    )
                )
                resumed = alert_for_transition(
                    signed_out, ok_state, "ok", target_id=target_id
                )
                assert resumed is not None
                self.assertIn(display, resumed.title)
                self.assertIn(display, resumed.message)

    def test_weekly_guarded_transition_is_silent(self) -> None:
        guarded = _state(last_outcome=OUTCOME_WEEKLY_GUARDED)
        self.assertIsNone(
            alert_for_transition(
                EMPTY_TARGET_STATE, guarded, "weekly <= 20%", target_id="agy_gemini"
            )
        )

    def test_maybe_alert_calls_notifier_only_when_owed(self) -> None:
        sent: list[Alert] = []
        before = _state(last_outcome="failed", consecutive_failures=11)
        after = _state(last_outcome="failed", consecutive_failures=12)
        alert = maybe_alert(
            before,
            after,
            target_id="agy_gemini",
            notifier=sent.append,
            detail="timeout",
        )
        assert alert is not None
        self.assertEqual(sent, [alert])
        self.assertIn("Gemini", alert.title)
        self.assertIn("Gemini", alert.message)

        sent.clear()
        silent = maybe_alert(
            EMPTY_TARGET_STATE,
            _state(last_outcome="ok"),
            target_id="agy_3p",
            notifier=sent.append,
        )
        self.assertIsNone(silent)
        self.assertEqual(sent, [])

    def test_notify_transition_sends_and_warns_on_refusal(self) -> None:
        before = _state(last_outcome="failed", consecutive_failures=11)
        after = _state(last_outcome="failed", consecutive_failures=12)
        err = io.StringIO()
        runner = ScriptedRunner({(_OSASCRIPT, "-e"): [(1, "", "denied")]})
        notify_transition(
            before,
            after,
            "timeout",
            run=runner,
            platform="darwin",
            err=err,
            target_id="agy_3p",
        )
        self.assertIn("WARNING: could not show the alert notification", err.getvalue())
        self.assertIn("Antigravity other models", runner.calls[0].argv[-2])

        err_ok = io.StringIO()
        ok_runner = ScriptedRunner({(_OSASCRIPT, "-e"): [(0, "", "")]})
        notify_transition(
            before,
            after,
            "timeout",
            run=ok_runner,
            platform="darwin",
            err=err_ok,
            target_id="agy_gemini",
        )
        self.assertEqual(err_ok.getvalue(), "")

        noop_runner = ScriptedRunner({})
        notify_transition(
            EMPTY_TARGET_STATE,
            _state(last_outcome="ok"),
            "ok",
            run=noop_runner,
            platform="darwin",
            err=io.StringIO(),
            target_id="claude",
        )
        self.assertEqual(noop_runner.calls, [])


class IsFailingTest(unittest.TestCase):
    """The streak status reports is the same threshold the alert fires at."""

    def test_the_threshold_is_where_failing_starts(self) -> None:
        self.assertFalse(is_failing(11))
        self.assertTrue(is_failing(12))


class NotifyCommandTest(unittest.TestCase):
    """Command construction delegates to `desktop_notify` for each platform."""

    def test_the_command_passes_title_then_message_as_arguments(self) -> None:
        built = build_notify_command(Alert("T", "M"), platform="darwin", environ={})
        assert built is not None
        argv, env = built
        self.assertEqual(
            argv,
            [
                _OSASCRIPT,
                "-e",
                "on run argv",
                "-e",
                "display notification (item 2 of argv) with title (item 1 of argv)",
                "-e",
                "end run",
                "--",
                "T",
                "M",
            ],
        )
        self.assertEqual(env, {})

    def test_a_separator_ends_option_parsing_just_before_the_title(self) -> None:
        # Regression: without `--`, a title starting with `-` is read as an osascript
        # option: a usage error, exit 2, and no notification.
        built = build_notify_command(Alert("-T", "-M"), platform="darwin", environ={})
        assert built is not None
        command, _env = built
        self.assertEqual(command[-3:], ["--", "-T", "-M"])
        self.assertEqual(command.count("--"), 1)

    def test_win32_builds_powershell_argv_and_toast_env(self) -> None:
        built = build_notify_command(
            Alert("T", "M"), platform="win32", environ={"SYSTEMROOT": r"D:\Win"}
        )
        assert built is not None
        argv, env = built
        self.assertEqual(
            argv[:4],
            [
                r"D:\Win\System32\WindowsPowerShell\v1.0\powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-EncodedCommand",
            ],
        )
        self.assertEqual(env["DESKTOP_NOTIFY_TITLE"], "T")
        self.assertEqual(env["DESKTOP_NOTIFY_BODY"], "M")
        self.assertEqual(env["DESKTOP_NOTIFY_APP_ID"], desktop_notify.DEFAULT_APP_ID)
        self.assertEqual(env["SYSTEMROOT"], r"D:\Win")

    def test_unsupported_platform_returns_none(self) -> None:
        self.assertIsNone(
            build_notify_command(Alert("T", "M"), platform="linux", environ={})
        )


class SendAlertTest(unittest.TestCase):
    """What a notification run reports back, through a scripted runner."""

    def test_a_shown_notification_reports_nothing(self) -> None:
        alert = Alert("T", "M")
        runner = ScriptedRunner({(_OSASCRIPT, "-e"): [(0, "", "")]})
        self.assertIsNone(send_alert(runner, alert, platform="darwin", environ={}))
        built = build_notify_command(alert, platform="darwin", environ={})
        assert built is not None
        argv, env = built
        self.assertEqual(
            runner.calls,
            [Call(argv, NOTIFY_TIMEOUT_SECONDS, env, None)],
        )

    def test_a_refused_notification_reports_the_exit_and_error(self) -> None:
        runner = ScriptedRunner({(_OSASCRIPT, "-e"): [(1, "", "execution error\n")]})
        self.assertEqual(
            send_alert(runner, Alert("T", "M"), platform="darwin", environ={}),
            "exit 1: execution error",
        )

    def test_unsupported_platform_reports_reason_and_runs_nothing(self) -> None:
        runner = ScriptedRunner({})
        self.assertEqual(
            send_alert(runner, Alert("T", "M"), platform="linux", environ={}),
            "alert notifications are not supported on linux",
        )
        self.assertEqual(runner.calls, [])

    def test_module_does_not_name_osascript(self) -> None:
        source = (_TOOL_ROOT / "src" / "failure_alert.py").read_text(encoding="utf-8")
        self.assertNotIn("/usr/bin/osascript", source)
        self.assertFalse(hasattr(failure_alert, "OSASCRIPT"))

    def test_win32_reaches_powershell_argv_through_runner(self) -> None:
        ps_exe = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
        runner = ScriptedRunner({(ps_exe, "-NoProfile"): [(0, "", "")]})
        res = send_alert(runner, Alert("T", "M"), platform="win32", environ={})
        self.assertIsNone(res)
        self.assertEqual(len(runner.calls), 1)
        call = runner.calls[0]
        expected = [ps_exe, "-NoProfile", "-NonInteractive", "-EncodedCommand"]
        self.assertEqual(call.argv[:4], expected)
        assert call.env is not None
        self.assertEqual(call.env["DESKTOP_NOTIFY_TITLE"], "T")
        self.assertEqual(call.env["DESKTOP_NOTIFY_BODY"], "M")
        self.assertIn("DESKTOP_NOTIFY_APP_ID", call.env)


def _argv_route_skip_reason(
    environ: Mapping[str, str], osascript: str | None
) -> str | None:
    """Why the live argv tests must not run under *environ*, else None.

    *osascript* is where a PATH lookup found it, or None when it found nothing.
    """
    if environ.get(_OFFLINE_ENV) == "1":
        return f"{_OFFLINE_ENV}=1 - live osascript argv tests skipped"
    if osascript is None:
        return "needs osascript on PATH"
    return None


_ARGV_ROUTE_SKIP = _argv_route_skip_reason(os.environ, _OSASCRIPT_PATH)


class ArgvRouteSkipTest(unittest.TestCase):
    """When the live argv tests below run, and why they are skipped otherwise."""

    def test_the_offline_switch_skips_them_even_with_osascript_present(self) -> None:
        self.assertEqual(
            _argv_route_skip_reason(
                {"USAGE_WINDOW_PRIMER_OFFLINE": "1"}, "/bin/osascript"
            ),
            "USAGE_WINDOW_PRIMER_OFFLINE=1 - live osascript argv tests skipped",
        )

    def test_a_missing_osascript_skips_them(self) -> None:
        self.assertEqual(_argv_route_skip_reason({}, None), "needs osascript on PATH")

    def test_they_run_with_osascript_present_and_the_switch_unset(self) -> None:
        self.assertIsNone(
            _argv_route_skip_reason(
                {"USAGE_WINDOW_PRIMER_OFFLINE": "0"}, "/bin/osascript"
            )
        )


@unittest.skipIf(_ARGV_ROUTE_SKIP is not None, _ARGV_ROUTE_SKIP or "")
class ArgvRouteTest(unittest.TestCase):
    """Text given to osascript as argv reaches the script byte for byte."""

    def test_hostile_text_passes_through_argv_unaltered(self) -> None:
        # The same route the notification takes, with RETURN in place of display
        # notification: the argument comes back on stdout instead of on screen.
        argv = [
            _OSASCRIPT,
            "-e",
            "on run argv",
            "-e",
            "return item 2 of argv",
            "-e",
            "end run",
            "title",
            _HOSTILE_TEXT,
        ]
        code, out, err = run_process(argv, NOTIFY_TIMEOUT_SECONDS, None, None)
        self.assertEqual(code, 0, err)
        self.assertEqual(out.removesuffix("\n"), _HOSTILE_TEXT)

    def test_a_dash_leading_title_reaches_the_script_as_an_argument(self) -> None:
        # The shipped command itself, with its display line swapped for one that returns
        # both arguments. Everything osascript parses (the options, any separator, the
        # argv) is the real command's, and nothing is shown on screen.
        built = build_notify_command(
            Alert(_HOSTILE_TEXT, _HOSTILE_TEXT), platform="darwin", environ={}
        )
        assert built is not None
        command, _env = built
        display_line = command.index(_DISPLAY_LINE)
        command[display_line] = 'return (item 1 of argv) & "|" & (item 2 of argv)'
        code, out, err = run_process(command, NOTIFY_TIMEOUT_SECONDS, None, None)
        self.assertEqual(code, 0, err)
        self.assertEqual(out.removesuffix("\n"), f"{_HOSTILE_TEXT}|{_HOSTILE_TEXT}")


@unittest.skipUnless(_OSACOMPILE_PATH, "needs osacompile on PATH")
class NotifyScriptCompilesTest(unittest.TestCase):
    """The shipped notification script compiles; compiling it shows nothing."""

    def test_the_notification_script_compiles(self) -> None:
        # Otherwise only the opt-in live test would meet a typo in the script, and the
        # one push channel would stay broken in silence. The script lines are sliced out
        # of the real command, between `osascript` and the `--` before the arguments.
        built = build_notify_command(Alert("T", "M"), platform="darwin", environ={})
        assert built is not None
        command, _env = built
        script_options = command[1 : command.index("--")]
        self.assertTrue(all(option == "-e" for option in script_options[::2]))
        with tempfile.TemporaryDirectory() as scratch:
            compiled = Path(scratch) / "notify.scpt"
            argv = [_OSACOMPILE, "-o", str(compiled), *script_options]
            code, _out, err = run_process(argv, _COMPILE_TIMEOUT_SECONDS, None, None)
        self.assertEqual(code, 0, err)


if __name__ == "__main__":
    unittest.main()
