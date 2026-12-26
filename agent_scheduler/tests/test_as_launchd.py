#!/usr/bin/env python3
"""Tests for the macOS launchd backend (``src/as_launchd.py``)."""

from __future__ import annotations

import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path

from _as_fixtures import (
    SAMPLE_ENVIRON,
    SAMPLE_NAME,
    SAMPLES_DIR,
    UID,
    FakeRunner,
    sample_spec,
)

import agent_scheduler
import launchd_agent
from agent_scheduler import JobReading, JobSpec, JobState, SchedulerError

LAUNCHCTL = "/bin/launchctl"
TARGET = f"gui/{UID}/{SAMPLE_NAME}"
DOMAIN = f"gui/{UID}"
OK = (0, "", "")
ABSENT = (113, "", "Could not find service in domain\n")
LOADED_RUNNING = (0, "\tstate = running\n", "")
LOADED_IDLE = (0, "\tstate = not running\n", "")
LOADED_NO_STATE = (0, "\tpid = 42\n", "")


def _disabled_out(value: str) -> tuple[int, str, str]:
    return (0, f'disabled services = {{\n\t"{SAMPLE_NAME}" => {value}\n}}\n', "")


def _scheduler(
    fake: FakeRunner, home: Path, environ: dict[str, str] | None = None
) -> agent_scheduler.Scheduler:
    return agent_scheduler.select_scheduler(
        "darwin",
        home=home,
        environ=SAMPLE_ENVIRON if environ is None else environ,
        run=fake.run,
        clock=fake.clock,
        sleep=fake.sleep,
        uid=UID,
    )


class LaunchdInstallAndRenderTests(unittest.TestCase):
    """Plist rendering (golden + keep_running + login-only) and install confirmation."""

    def test_install_writes_golden_plist_and_confirms_loaded(self) -> None:
        fake = FakeRunner(self)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            plist_path = home / "Library" / "LaunchAgents" / f"{SAMPLE_NAME}.plist"
            fake.expect([LAUNCHCTL, "bootout", TARGET], ABSENT)
            fake.expect([LAUNCHCTL, "print", TARGET], ABSENT)
            fake.expect([LAUNCHCTL, "enable", TARGET], OK)
            fake.expect([LAUNCHCTL, "bootstrap", DOMAIN, str(plist_path)], OK)
            fake.expect([LAUNCHCTL, "print", TARGET], LOADED_IDLE)
            _scheduler(fake, home).install(sample_spec())
            expected = (SAMPLES_DIR / f"{SAMPLE_NAME}.plist").read_bytes()
            self.assertEqual(plist_path.read_bytes(), expected)
        fake.assert_done()

    def test_keep_running_builds_interactive_restart_after_failure_plist(self) -> None:
        fake = FakeRunner(self)
        spec = JobSpec(
            name=SAMPLE_NAME,
            program="/Applications/Example.app/Contents/MacOS/example",
            arguments=("--tray",),
            description="Example tray",
            schedule=None,
            at_login=True,
            keep_running=True,
            environment={"EXAMPLE_MODE": "tray"},
        )
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            plist_path = home / "Library" / "LaunchAgents" / f"{SAMPLE_NAME}.plist"
            fake.expect([LAUNCHCTL, "bootout", TARGET], ABSENT)
            fake.expect([LAUNCHCTL, "print", TARGET], ABSENT)
            fake.expect([LAUNCHCTL, "enable", TARGET], OK)
            fake.expect([LAUNCHCTL, "bootstrap", DOMAIN, str(plist_path)], OK)
            fake.expect([LAUNCHCTL, "print", TARGET], LOADED_RUNNING)
            _scheduler(fake, home).install(spec)
            parsed = plistlib.loads(plist_path.read_bytes())
        self.assertEqual(parsed["KeepAlive"], {"SuccessfulExit": False})
        self.assertEqual(parsed["ProcessType"], "Interactive")
        self.assertEqual(
            parsed["WorkingDirectory"], "/Applications/Example.app/Contents/MacOS"
        )
        self.assertEqual(parsed["StandardOutPath"], "/dev/null")
        self.assertEqual(parsed["StandardErrorPath"], "/dev/null")
        self.assertEqual(parsed["EnvironmentVariables"]["EXAMPLE_MODE"], "tray")
        fake.assert_done()

    def test_login_only_without_keep_running_sets_keep_alive_false(self) -> None:
        fake = FakeRunner(self)
        spec = JobSpec(
            name=SAMPLE_NAME,
            program="/opt/example/once",
            arguments=(),
            description="Run once at login",
            schedule=None,
            at_login=True,
            keep_running=False,
            working_directory="/opt/example",
            log_dir="/var/tmp/example-logs",
        )
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            plist_path = home / "Library" / "LaunchAgents" / f"{SAMPLE_NAME}.plist"
            fake.expect([LAUNCHCTL, "bootout", TARGET], ABSENT)
            fake.expect([LAUNCHCTL, "print", TARGET], ABSENT)
            fake.expect([LAUNCHCTL, "enable", TARGET], OK)
            fake.expect([LAUNCHCTL, "bootstrap", DOMAIN, str(plist_path)], OK)
            fake.expect([LAUNCHCTL, "print", TARGET], LOADED_IDLE)
            _scheduler(fake, home).install(spec)
            parsed = plistlib.loads(plist_path.read_bytes())
        self.assertIs(parsed["KeepAlive"], False)
        self.assertIs(parsed["RunAtLoad"], True)
        self.assertEqual(parsed["WorkingDirectory"], "/opt/example")
        self.assertEqual(
            parsed["StandardOutPath"], f"/var/tmp/example-logs/{SAMPLE_NAME}.out.log"
        )
        fake.assert_done()

    def test_install_wraps_launchd_error_as_scheduler_error(self) -> None:
        fake = FakeRunner(self)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            fake.expect([LAUNCHCTL, "bootout", TARGET], ABSENT)
            fake.expect([LAUNCHCTL, "print", TARGET], (1, "", "boom\n"))
            with self.assertRaises(SchedulerError):
                _scheduler(fake, home).install(sample_spec())
        fake.assert_done()

    def test_scheduled_plist_refuses_dyld_bad_key_and_control_env(self) -> None:
        base = sample_spec()
        bad_envs = [
            {"DYLD_INSERT_LIBRARIES": "/tmp/evil.dylib"},
            {"1BAD_KEY": "ok"},
            {"GOOD_KEY": "has\x00nul"},
            {"GOOD_KEY": "has\nnewline"},
        ]
        for env in bad_envs:
            spec = JobSpec(
                name=base.name,
                program=base.program,
                arguments=base.arguments,
                description=base.description,
                schedule=base.schedule,
                at_login=base.at_login,
                environment=env,
            )
            with self.subTest(env=env), self.assertRaises(ValueError):
                _scheduler(FakeRunner(self), Path("/tmp")).install(spec)


class LaunchdLifecycleTests(unittest.TestCase):
    """Uninstall, read, set_enabled, and start on the launchd backend."""

    def test_uninstall_confirms_absent_and_removes_plist(self) -> None:
        fake = FakeRunner(self)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            plist_path = home / "Library" / "LaunchAgents" / f"{SAMPLE_NAME}.plist"
            plist_path.parent.mkdir(parents=True)
            plist_path.write_bytes(b"placeholder")
            fake.expect([LAUNCHCTL, "bootout", TARGET], OK)
            fake.expect([LAUNCHCTL, "print", TARGET], ABSENT)
            _scheduler(fake, home).uninstall(SAMPLE_NAME)
            self.assertFalse(plist_path.exists())
        fake.assert_done()

    def test_uninstall_wraps_launchd_error(self) -> None:
        fake = FakeRunner(self)
        with tempfile.TemporaryDirectory() as tmp:
            fake.expect([LAUNCHCTL, "bootout", TARGET], OK)
            fake.expect([LAUNCHCTL, "print", TARGET], (1, "", "denied\n"))
            with self.assertRaises(SchedulerError):
                _scheduler(fake, Path(tmp)).uninstall(SAMPLE_NAME)
        fake.assert_done()

    def test_read_maps_loaded_running_idle_unknown_state(self) -> None:
        cases = [
            (LOADED_RUNNING, JobReading(JobState.INSTALLED, True, "")),
            (LOADED_IDLE, JobReading(JobState.INSTALLED, False, "")),
            (LOADED_NO_STATE, JobReading(JobState.INSTALLED, None, "")),
        ]
        for answer, expected in cases:
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as tmp:
                fake = FakeRunner(self)
                fake.expect([LAUNCHCTL, "print", TARGET], answer)
                self.assertEqual(
                    _scheduler(fake, Path(tmp)).read(SAMPLE_NAME), expected
                )
                fake.assert_done()

    def test_read_distinguishes_absent_disabled_and_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            # Absent without plist
            fake = FakeRunner(self)
            fake.expect([LAUNCHCTL, "print", TARGET], ABSENT)
            self.assertEqual(
                _scheduler(fake, home).read(SAMPLE_NAME),
                JobReading(JobState.ABSENT, False, ""),
            )
            fake.assert_done()

            # Plist present + disabled override -> DISABLED
            plist_path = home / "Library" / "LaunchAgents" / f"{SAMPLE_NAME}.plist"
            plist_path.parent.mkdir(parents=True)
            plist_path.write_bytes(b"placeholder")
            fake = FakeRunner(self)
            fake.expect([LAUNCHCTL, "print", TARGET], ABSENT)
            fake.expect(
                [LAUNCHCTL, "print-disabled", DOMAIN], _disabled_out("disabled")
            )
            self.assertEqual(
                _scheduler(fake, home).read(SAMPLE_NAME),
                JobReading(JobState.DISABLED, False, ""),
            )
            fake.assert_done()

            # Plist present + enabled override -> ABSENT
            fake = FakeRunner(self)
            fake.expect([LAUNCHCTL, "print", TARGET], ABSENT)
            fake.expect([LAUNCHCTL, "print-disabled", DOMAIN], _disabled_out("enabled"))
            self.assertEqual(
                _scheduler(fake, home).read(SAMPLE_NAME),
                JobReading(JobState.ABSENT, False, ""),
            )
            fake.assert_done()

            # Plist present + print-disabled failure -> UNKNOWN
            fake = FakeRunner(self)
            fake.expect([LAUNCHCTL, "print", TARGET], ABSENT)
            fake.expect([LAUNCHCTL, "print-disabled", DOMAIN], (1, "", "err\n"))
            reading = _scheduler(fake, home).read(SAMPLE_NAME)
            self.assertEqual(reading.state, JobState.UNKNOWN)
            self.assertIsNone(reading.running)
            self.assertTrue(reading.why)
            fake.assert_done()

    def test_read_never_raises_on_print_error_or_bad_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            fake = FakeRunner(self)
            fake.expect([LAUNCHCTL, "print", TARGET], (1, "", "err\n"))
            reading = _scheduler(fake, home).read(SAMPLE_NAME)
            self.assertEqual(reading.state, JobState.UNKNOWN)
            self.assertIsNone(reading.running)
            self.assertIn("exit 1", reading.why)
            fake.assert_done()

            bad = _scheduler(FakeRunner(self), home).read("../bad")
            self.assertEqual(bad.state, JobState.UNKNOWN)
            self.assertIsNone(bad.running)
            self.assertTrue(bad.why)

    def test_read_ignores_symlinked_plist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            outside = home / "outside.plist"
            outside.write_bytes(b"placeholder")
            plist_path = home / "Library" / "LaunchAgents" / f"{SAMPLE_NAME}.plist"
            plist_path.parent.mkdir(parents=True)
            plist_path.symlink_to(outside)
            fake = FakeRunner(self)
            fake.expect([LAUNCHCTL, "print", TARGET], ABSENT)
            self.assertEqual(
                _scheduler(fake, home).read(SAMPLE_NAME),
                JobReading(JobState.ABSENT, False, ""),
            )
            fake.assert_done()

    def test_set_enabled_toggles_and_wraps_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            plist_path = home / "Library" / "LaunchAgents" / f"{SAMPLE_NAME}.plist"
            plist_path.parent.mkdir(parents=True)
            plist_path.write_bytes(b"placeholder")

            # Disable
            fake = FakeRunner(self)
            fake.expect([LAUNCHCTL, "disable", TARGET], OK)
            fake.expect([LAUNCHCTL, "bootout", TARGET], OK)
            fake.expect([LAUNCHCTL, "print", TARGET], ABSENT)
            fake.expect(
                [LAUNCHCTL, "print-disabled", DOMAIN], _disabled_out("disabled")
            )
            _scheduler(fake, home).set_enabled(SAMPLE_NAME, False)
            fake.assert_done()

            # Enable
            fake = FakeRunner(self)
            fake.expect([LAUNCHCTL, "enable", TARGET], OK)
            fake.expect([LAUNCHCTL, "print", TARGET], ABSENT)
            fake.expect([LAUNCHCTL, "bootstrap", DOMAIN, str(plist_path)], OK)
            fake.expect([LAUNCHCTL, "print", TARGET], LOADED_IDLE)
            fake.expect([LAUNCHCTL, "print-disabled", DOMAIN], _disabled_out("enabled"))
            _scheduler(fake, home).set_enabled(SAMPLE_NAME, True)
            fake.assert_done()

            # Error wrapping (missing plist on enable)
            plist_path.unlink()
            with self.assertRaises(SchedulerError):
                _scheduler(FakeRunner(self), home).set_enabled(SAMPLE_NAME, True)

    def test_start_kickstarts_and_polls_until_running(self) -> None:
        fake = FakeRunner(self)
        with tempfile.TemporaryDirectory() as tmp:
            fake.expect([LAUNCHCTL, "kickstart", TARGET], OK)
            fake.expect([LAUNCHCTL, "print", TARGET], LOADED_IDLE)
            fake.expect([LAUNCHCTL, "print", TARGET], LOADED_RUNNING)
            _scheduler(fake, Path(tmp)).start(SAMPLE_NAME)
        self.assertEqual(len(fake.sleeps), 1)
        fake.assert_done()

    def test_start_handles_timeout_oserror_unknown_and_deadline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            # Kickstart raises OSError -> SchedulerError
            fake = FakeRunner(self)
            fake.expect([LAUNCHCTL, "kickstart", TARGET], OSError("missing"))
            with self.assertRaises(SchedulerError):
                _scheduler(fake, home).start(SAMPLE_NAME)
            fake.assert_done()

            # Kickstart times out, then read-back succeeds
            fake = FakeRunner(self)
            fake.expect(
                [LAUNCHCTL, "kickstart", TARGET],
                subprocess.TimeoutExpired([LAUNCHCTL], 10.0),
            )
            fake.expect([LAUNCHCTL, "print", TARGET], LOADED_RUNNING)
            _scheduler(fake, home).start(SAMPLE_NAME)
            fake.assert_done()

            # Read-back answers UNKNOWN -> SchedulerError immediately
            fake = FakeRunner(self)
            fake.expect([LAUNCHCTL, "kickstart", TARGET], (1, "", "not loaded\n"))
            fake.expect([LAUNCHCTL, "print", TARGET], (1, "", "broken\n"))
            with self.assertRaisesRegex(SchedulerError, "not loaded"):
                _scheduler(fake, home).start(SAMPLE_NAME)
            fake.assert_done()

            # Deadline expires without running -> SchedulerError
            fake = FakeRunner(self)
            fake.expect([LAUNCHCTL, "kickstart", TARGET], OK)
            # One read at the start, then one after each pause until the deadline.
            polls = launchd_agent.DEFAULT_DEADLINE_S / launchd_agent.POLL_S
            for _ in range(int(polls) + 1):
                fake.expect([LAUNCHCTL, "print", TARGET], LOADED_IDLE)
            with self.assertRaisesRegex(SchedulerError, "never read running"):
                _scheduler(fake, home).start(SAMPLE_NAME)
            fake.assert_done()

    def test_start_fails_fast_on_absent_and_preserves_timeout_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            # ABSENT fails fast without polling until deadline
            fake = FakeRunner(self)
            fake.expect([LAUNCHCTL, "kickstart", TARGET], OK)
            fake.expect([LAUNCHCTL, "print", TARGET], ABSENT)
            with self.assertRaisesRegex(SchedulerError, "not loaded"):
                _scheduler(fake, home).start(SAMPLE_NAME)
            self.assertEqual(fake.sleeps, [])
            fake.assert_done()

            # Kickstart timeout context is preserved when read-back fails
            fake = FakeRunner(self)
            fake.expect(
                [LAUNCHCTL, "kickstart", TARGET],
                subprocess.TimeoutExpired([LAUNCHCTL], 10.0),
            )
            fake.expect([LAUNCHCTL, "print", TARGET], ABSENT)
            with self.assertRaisesRegex(SchedulerError, "timed out"):
                _scheduler(fake, home).start(SAMPLE_NAME)
            fake.assert_done()


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    unittest.main()
