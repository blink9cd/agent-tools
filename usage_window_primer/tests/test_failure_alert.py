"""The failure-streak alert: when it fires, what it says, and how it reaches `desktop_notify`.

Everything here is pure or runs against a `ScriptedRunner` with a temporary state
directory, proving that macOS hands off to `Usage Window Primer.app` via
`usage-window-primer://alert` when `app-notifications.json` allows it (and stays silent
without falling back to `osascript` otherwise), Windows uses PowerShell toast
notifications, and other platforms report unsupported without running anything.
"""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
    Call,
    ScriptedRunner,
    allow_notifications,
    read_alert_notice,
)
import failure_alert  # noqa: E402 - same bootstrap
from failure_alert import (  # noqa: E402 - same bootstrap
    ALERT_SCHEME,
    Alert,
    alert_for,
    alert_for_transition,
    is_failing,
    maybe_alert,
    notify_transition,
    send_alert,
)
import app_handoff  # noqa: E402 - failure_alert's bootstrap put it on sys.path
import atomic_write  # noqa: E402 - same bootstrap
from state_store import EMPTY_TARGET_STATE, TargetState  # noqa: E402 - same bootstrap
from window_rules import OUTCOME_WEEKLY_GUARDED  # noqa: E402 - same bootstrap

_OPEN = app_handoff.OPEN
_OPEN_BG = app_handoff.OPEN_BACKGROUND
_ALERT_URL = f"{ALERT_SCHEME}://alert"

_CLAUDE_FAILING_TITLE = "Claude usage window primer is failing"
_CLAUDE_RECOVERED_TITLE = "Claude usage window primer recovered"
_MESSAGE_MAX_CHARS = 200
_LONG_DETAIL_CHARS = 1000
_NOW = datetime(2026, 1, 1, 14, 0, tzinfo=UTC)
# Built with chr() rather than typed as escapes: an editing tool can decode a typed escape
# into the raw character, and a raw lone surrogate cannot even be saved as UTF-8.
_NUL = chr(0)
_LONE_SURROGATE = chr(0xD800)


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
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            allow_notifications(state_dir)
            err = io.StringIO()
            runner = ScriptedRunner({(_OPEN, _OPEN_BG): [(1, "", "denied")]})
            notify_transition(
                before,
                after,
                "timeout",
                state_dir=state_dir,
                run=runner,
                platform="darwin",
                err=err,
                target_id="agy_3p",
            )
            self.assertIn(
                "WARNING: could not show the alert notification", err.getvalue()
            )
            notice = read_alert_notice(state_dir)
            self.assertIn("Antigravity other models", notice["title"])

            err_ok = io.StringIO()
            ok_runner = ScriptedRunner({(_OPEN, _OPEN_BG): [(0, "", "")]})
            notify_transition(
                before,
                after,
                "timeout",
                state_dir=state_dir,
                run=ok_runner,
                platform="darwin",
                err=err_ok,
                target_id="agy_gemini",
            )
            self.assertEqual(err_ok.getvalue(), "")
            self.assertIn("Gemini", read_alert_notice(state_dir)["title"])

            noop_runner = ScriptedRunner({})
            notify_transition(
                EMPTY_TARGET_STATE,
                _state(last_outcome="ok"),
                "ok",
                state_dir=state_dir,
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


class SendAlertTest(unittest.TestCase):
    """What a notification run reports back, through a scripted runner."""

    def test_darwin_handoff_writes_notice_and_launches_open(self) -> None:
        alert = Alert("T", "M")
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            allow_notifications(state_dir)
            runner = ScriptedRunner({(_OPEN, _OPEN_BG): [(0, "", "")]})
            self.assertIsNone(
                send_alert(
                    runner,
                    alert,
                    state_dir=state_dir,
                    platform="darwin",
                    environ={"HOME": "/tmp/example"},
                )
            )
            self.assertEqual(
                runner.calls,
                [
                    Call(
                        [_OPEN, _OPEN_BG, _ALERT_URL],
                        app_handoff.OPEN_TIMEOUT_S,
                        {"HOME": "/tmp/example"},
                        None,
                    )
                ],
            )
            notice = read_alert_notice(state_dir)
            self.assertEqual(notice["title"], "T")
            self.assertEqual(notice["message"], "M")
            self.assertTrue(notice["id"])

    def test_darwin_skips_silently_without_permission_file_and_never_uses_osascript(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            runner = ScriptedRunner({})
            self.assertIsNone(
                send_alert(
                    runner,
                    Alert("T", "M"),
                    state_dir=state_dir,
                    platform="darwin",
                    environ={},
                )
            )
            self.assertEqual(runner.calls, [])
            self.assertFalse((state_dir / app_handoff.ALERT_NOTICE_FILE).exists())

            allow_notifications(state_dir, allowed=False)
            self.assertIsNone(
                send_alert(
                    runner,
                    Alert("T", "M"),
                    state_dir=state_dir,
                    platform="darwin",
                    environ={},
                )
            )
            self.assertEqual(runner.calls, [])

    def test_a_refused_notification_reports_the_exit_and_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            allow_notifications(state_dir)
            runner = ScriptedRunner({(_OPEN, _OPEN_BG): [(1, "", "launch failed\n")]})
            self.assertEqual(
                send_alert(
                    runner,
                    Alert("T", "M"),
                    state_dir=state_dir,
                    platform="darwin",
                    environ={},
                ),
                "exit 1: launch failed",
            )

    def test_notice_write_failure_reports_problem_without_running_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            allow_notifications(state_dir)
            runner = ScriptedRunner({})
            with mock.patch.object(
                atomic_write, "replace_bytes", side_effect=OSError("disk full")
            ):
                problem = send_alert(
                    runner,
                    Alert("T", "M"),
                    state_dir=state_dir,
                    platform="darwin",
                    environ={},
                )
            self.assertEqual(problem, "could not write alert notice")
            self.assertEqual(runner.calls, [])

    def test_unsupported_platform_reports_reason_and_runs_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runner = ScriptedRunner({})
            self.assertEqual(
                send_alert(
                    runner,
                    Alert("T", "M"),
                    state_dir=Path(tmp),
                    platform="linux",
                    environ={},
                ),
                "alert notifications are not supported on linux",
            )
            self.assertEqual(runner.calls, [])

    def test_module_does_not_name_osascript(self) -> None:
        source = (_TOOL_ROOT / "src" / "failure_alert.py").read_text(encoding="utf-8")
        self.assertNotIn("/usr/bin/osascript", source)
        self.assertNotIn("osascript", source)
        self.assertFalse(hasattr(failure_alert, "OSASCRIPT"))

    def test_win32_reaches_powershell_argv_through_runner(self) -> None:
        ps_exe = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
        runner = ScriptedRunner({(ps_exe, "-NoProfile"): [(0, "", "")]})
        with tempfile.TemporaryDirectory() as tmp:
            res = send_alert(
                runner,
                Alert("T", "M"),
                state_dir=Path(tmp),
                platform="win32",
                environ={},
            )
        self.assertIsNone(res)
        self.assertEqual(len(runner.calls), 1)
        call = runner.calls[0]
        expected = [ps_exe, "-NoProfile", "-NonInteractive", "-EncodedCommand"]
        self.assertEqual(call.argv[:4], expected)
        assert call.env is not None
        self.assertEqual(call.env["DESKTOP_NOTIFY_TITLE"], "T")
        self.assertEqual(call.env["DESKTOP_NOTIFY_BODY"], "M")
        self.assertIn("DESKTOP_NOTIFY_APP_ID", call.env)
        # No alert-notice.json is written on win32.
        self.assertFalse((Path(tmp) / app_handoff.ALERT_NOTICE_FILE).exists())


if __name__ == "__main__":
    unittest.main()
