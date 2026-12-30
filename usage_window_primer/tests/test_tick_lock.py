"""Two ticks never run at once, so one cannot write over a ping the other recorded."""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Mapping
from dataclasses import replace
from datetime import timedelta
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
    RESET_AT,
    RESET_EPOCH,
    SUCCESS_RESULT,
    RunResult,
    agy_usage_json,
    allow_notifications,
    rate_limit_line,
    stream,
)
from _usage_fakes import make_usage  # noqa: E402 - same bootstrap
import failure_alert as _failure_alert  # noqa: E402, F401 - puts desktop_notify on sys.path
import check_gap  # noqa: E402 - same bootstrap
import app_handoff  # noqa: E402 - failure_alert's bootstrap put it on sys.path
from state_store import (  # noqa: E402 - same bootstrap
    EMPTY_TARGET_STATE,
    TARGET_IDS,
    TargetState,
    load_state,
    save_state,
)
from tick_lock import LOCK_FILENAME, tick_lock  # noqa: E402 - same bootstrap
from usage_window_primer import (  # noqa: E402 - same bootstrap
    EXIT_FAILED,
    EXIT_OK,
    EXIT_SKIPPED,
    EXIT_USAGE,
    main,
)

_PING_OK: RunResult = (
    0,
    stream(rate_limit_line("allowed", RESET_EPOCH), SUCCESS_RESULT),
    "",
)
_READ = (FAKE_CLAUDE, "/usage")
_CHILD_TIMEOUT_SECONDS = 60.0
# Takes the lock in the folder its first argument names, says so, and is then killed.
_HOLDER = (
    "import sys, time; sys.path.insert(0, sys.argv[2]); from pathlib import Path\n"
    "from tick_lock import tick_lock\n"
    "with tick_lock(Path(sys.argv[1])) as held:\n"
    "    print(held, flush=True); time.sleep(600)\n"
)
_SRC = Path(__file__).resolve().parents[1] / "src"
_COMMANDS_SWIFT = (
    Path(__file__).resolve().parents[2]
    / "usage_window_primer_menubar/app/Sources/PrimerCore/Commands.swift"
)
# What starting, killing and reaping nine slow commands may add to their own limits.
_OVERHEAD_SECONDS = 60


class _TickCase(unittest.TestCase):
    """A private state directory and a way to tick in it."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.state_dir = (self.home / "state").resolve()
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)
        self.argv = ["--mode", "tick", "--state-dir", str(self.state_dir)]

    def tearDown(self) -> None:
        self._tmp.cleanup()


class TickLockTest(_TickCase):
    """The lock itself."""

    def test_only_one_holder_at_a_time(self) -> None:
        with tick_lock(self.state_dir) as first, tick_lock(self.state_dir) as second:
            self.assertEqual((first, second), (True, False))
        with tick_lock(self.state_dir) as again:
            self.assertTrue(again)

    def test_a_missing_directory_has_nothing_to_guard(self) -> None:
        absent = self.home / "absent"
        with tick_lock(absent) as held:
            self.assertTrue(held)
        self.assertFalse(absent.exists())

    def test_a_killed_holder_leaves_no_lock_behind(self) -> None:
        argv = [sys.executable, "-c", _HOLDER, str(self.state_dir), str(_SRC)]
        with subprocess.Popen(argv, stdout=subprocess.PIPE, text=True) as holder:
            try:
                assert holder.stdout is not None
                self.assertEqual(holder.stdout.readline().strip(), "True")
                with tick_lock(self.state_dir) as held:
                    self.assertFalse(held)
            finally:
                holder.kill()
                holder.wait(timeout=_CHILD_TIMEOUT_SECONDS)
        # On Windows, the kernel releases byte-range locks shortly after process exit.
        deadline = time.monotonic() + 2.0
        reacquired = False
        while time.monotonic() < deadline:
            with tick_lock(self.state_dir) as held:
                if held:
                    reacquired = True
                    break
            time.sleep(0.02)
        self.assertTrue(reacquired)


class OverlappingTickTest(_TickCase):
    """Ping Now beside a scheduled tick."""

    def test_a_tick_started_during_another_cannot_lose_its_ping(self) -> None:
        install_config(self.state_dir, enabled=("claude",), show_usage=("agy_3p",))
        inner: list[tuple[int, str, list[list[str]]]] = []

        def outer_run(
            argv: list[str],
            timeout: float,
            env: Mapping[str, str] | None,
            cwd: Path | None,
        ) -> RunResult:
            """The first tick's runner: its shared read is slow, so a second tick starts."""
            del timeout, env, cwd
            if argv[0] == FAKE_AGY:
                answers = {
                    (FAKE_CLAUDE, "-p"): [_PING_OK],
                    (FAKE_AGY, "usage"): [(0, agy_usage_json(), "")],
                }
                seams, runner, out, _err = make_seams(self.home, answers)
                code = main(self.argv, seams=seams)
                inner.append((code, out.getvalue(), runner.commands()))
                return 0, agy_usage_json(), ""
            return _PING_OK

        seams, _runner, _out, _err = make_seams(self.home, {})
        self.assertEqual(main(self.argv, seams=replace(seams, run=outer_run)), EXIT_OK)
        ((code, text, commands),) = inner
        # One ping, not two: the second tick left everything to the first.
        self.assertEqual((code, commands), (EXIT_OK, []))
        self.assertIn("Another tick is still running", text)
        # It may be running for other targets, so its work is not claimed to be this one's.
        self.assertNotIn("work", text)
        claude = load_state(self.state_dir).targets["claude"]
        self.assertEqual(claude.window_ends_at, RESET_AT)

    def test_a_lock_that_cannot_be_opened_is_an_error_not_a_ping(self) -> None:
        install_config(self.state_dir)
        (self.state_dir / LOCK_FILENAME).mkdir()
        seams, runner, _out, err = make_seams(self.home, {})
        self.assertEqual(main(self.argv, seams=seams), EXIT_USAGE)
        self.assertEqual(runner.commands(), [])
        self.assertIn(f"ERROR: cannot lock {LOCK_FILENAME}", err.getvalue())

    def test_the_lock_file_is_private(self) -> None:
        install_config(self.state_dir, enabled=())
        seams, _runner, _out, _err = make_seams(self.home, {})
        self.assertEqual(main(self.argv, seams=seams), EXIT_OK)
        mode = (self.state_dir / LOCK_FILENAME).stat().st_mode
        self.assertEqual(mode & 0o077 if sys.platform != "win32" else 0, 0)


class SkippedTickTest(_TickCase):
    """What a skipped tick answers, to the tray and to the scheduler."""

    def _skip(self, *options: str) -> tuple[int, str, str]:
        """Run a tick while another holds the lock; its code, output, and errors."""
        seams, runner, out, err = make_seams(self.home, {})
        with tick_lock(self.state_dir) as held:
            self.assertTrue(held)
            code = main([*self.argv, *options], seams=seams)
        self.assertEqual(runner.commands(), [])
        return code, out.getvalue(), err.getvalue()

    def test_the_tray_is_told_by_an_exit_code_of_its_own(self) -> None:
        install_config(self.state_dir)
        code, text, _err = self._skip("--report-skip")
        self.assertEqual(code, EXIT_SKIPPED)
        self.assertNotIn(EXIT_SKIPPED, (EXIT_OK, EXIT_FAILED, EXIT_USAGE))
        self.assertIn("Another tick is still running", text)
        source = _COMMANDS_SWIFT.read_text(encoding="utf-8")
        self.assertIn(f"skippedExitCode: Int32 = {EXIT_SKIPPED}\n", source)
        self.assertIn('"--report-skip"', source)

    def test_a_tick_that_runs_ignores_the_option(self) -> None:
        install_config(self.state_dir, enabled=())
        seams, _runner, _out, _err = make_seams(self.home, {})
        self.assertEqual(main([*self.argv, "--report-skip"], seams=seams), EXIT_OK)

    def test_a_scheduled_skip_keeps_the_saved_verdict(self) -> None:
        failed = replace(
            EMPTY_TARGET_STATE, last_outcome="failed", consecutive_failures=1
        )
        slow = replace(
            failed, last_outcome="timed_out", slow_since=FIXED_NOW - timedelta(hours=1)
        )
        for name, state, enabled, options, expected in (
            ("healthy", EMPTY_TARGET_STATE, ("claude",), (), EXIT_OK),
            ("failed", failed, ("claude",), (), EXIT_FAILED),
            ("slow for an hour", slow, ("claude",), (), EXIT_FAILED),
            ("no longer pinged", failed, ("agy_3p",), (), EXIT_OK),
            ("not asked for", failed, ("claude",), ("--target", "agy_3p"), EXIT_OK),
        ):
            with self.subTest(name):
                install_config(self.state_dir, enabled=enabled)
                save_state(self.state_dir, make_state(claude=state))
                self.assertEqual(self._skip(*options)[0], expected)

    def test_a_scheduled_skip_before_the_start_is_quiet(self) -> None:
        install_config(self.state_dir, start=FIXED_NOW + timedelta(hours=1))
        failed = replace(EMPTY_TARGET_STATE, last_outcome="failed")
        save_state(self.state_dir, make_state(claude=failed))
        self.assertEqual(self._skip()[0], EXIT_OK)

    def test_a_scheduled_skip_with_no_install_says_so(self) -> None:
        code, _text, err = self._skip()
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("Reset Settings or Install", err)


class PingNowLimitTest(_TickCase):
    """The tray's own limit on Ping Now outlasts the slowest tick there can be."""

    def test_the_slowest_tick_fits_inside_ping_now(self) -> None:
        install_config(self.state_dir, enabled=TARGET_IDS, show_usage=TARGET_IDS)
        paused = TargetState(None, None, None, None, "signed_out", 0, FIXED_NOW)
        read = make_usage(checked_at=FIXED_NOW - timedelta(hours=1))
        slow = replace(EMPTY_TARGET_STATE, consecutive_failures=12)
        save_state(
            self.state_dir,
            make_state(
                claude=replace(paused, usage=read), agy_gemini=slow, agy_3p=slow
            ),
        )
        allow_notifications(self.state_dir)
        # Every command there is, each answering at the last moment: signed in again, the
        # pings through and confirmed, a usage read with no limits, and three notifications.
        answers: dict[tuple[str, str], list[RunResult]] = {
            (FAKE_CLAUDE, "auth"): [(0, '{"loggedIn": true}', "")],
            (FAKE_CLAUDE, "-p"): [_PING_OK],
            _READ: [(0, "", "")],
            (FAKE_AGY, "usage"): [(0, agy_usage_json(), "")],
            (FAKE_AGY, "--print"): [(0, "{}", "")],
            (app_handoff.OPEN, app_handoff.OPEN_BACKGROUND): [(0, "", "")],
        }
        seams, runner, _out, _err = make_seams(self.home, answers)
        self.assertEqual(main(self.argv, seams=seams), EXIT_OK)
        self.assertEqual(len(runner.calls), 12)
        worst = sum(call.timeout for call in runner.calls)
        source = _COMMANDS_SWIFT.read_text(encoding="utf-8")
        found = re.search(r"pingTimeoutSeconds: Double = (\d+)", source)
        assert found is not None
        self.assertGreaterEqual(int(found[1]), worst + _OVERHEAD_SECONDS)
        # Nor may a wait for it be taken for a night asleep.
        slack = check_gap.LATE_SLACK.total_seconds()
        self.assertGreaterEqual(slack, worst + _OVERHEAD_SECONDS)


if __name__ == "__main__":
    unittest.main()
