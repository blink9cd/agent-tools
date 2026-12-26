#!/usr/bin/env python3
"""Tests for the Windows Task Scheduler backend (``src/as_schtasks.py``)."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from collections.abc import Callable
from datetime import date
from pathlib import Path

from _as_fixtures import (
    SAMPLE_ENVIRON,
    SAMPLE_NAME,
    SAMPLES_DIR,
    SCHTASKS_EXE,
    FakeRunner,
    sample_spec,
)

import agent_scheduler
from agent_scheduler import JobReading, JobSpec, JobState, SchedulerError

TASK = agent_scheduler.task_path(SAMPLE_NAME)
FIXED_DATE = date(2026, 1, 5)
QUERY = [SCHTASKS_EXE, "/Query", "/TN", TASK, "/FO", "CSV", "/NH"]
DEFINITION = [SCHTASKS_EXE, "/Query", "/TN", TASK, "/XML"]
OK = (0, "SUCCESS: done.\r\n", "")
READY = (0, f'"{TASK}","N/A","Ready"\r\n', "")
RUNNING = (0, f'"{TASK}","N/A","Running"\r\n', "")
DISABLED = (0, f'"{TASK}","N/A","Disabled"\r\n', "")
SWITCHED_OFF = (
    0,
    "<Task><Settings><Enabled>false</Enabled></Settings></Task>",
    "",
)
SWITCHED_ON = (
    0,
    "<Task><Settings><Enabled>true</Enabled></Settings></Task>",
    "",
)
ABSENT = (1, "", "ERROR: The system cannot find the file specified.\r\n")
DENIED = (1, "", "ERROR: Access is denied.\r\n")


def _scheduler(
    fake: FakeRunner,
    home: Path,
    environ: dict[str, str] | None = None,
    today: Callable[[], date] = lambda: FIXED_DATE,
) -> agent_scheduler.Scheduler:
    return agent_scheduler.select_scheduler(
        "win32",
        home=home,
        environ=SAMPLE_ENVIRON if environ is None else environ,
        run=fake.run,
        clock=fake.clock,
        sleep=fake.sleep,
        today=today,
    )


class SchtasksInstallAndRenderTests(unittest.TestCase):
    """XML rendering (golden, keep_running, scheduled-only, env refusal) and install."""

    def test_install_writes_golden_xml_and_confirms_registered(self) -> None:
        fake = FakeRunner(self)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            xml_path = home / "AppData" / "Local" / "LocalAgents" / f"{SAMPLE_NAME}.xml"
            fake.expect(
                [SCHTASKS_EXE, "/Create", "/TN", TASK, "/XML", str(xml_path), "/F"], OK
            )
            fake.expect(QUERY, READY)
            _scheduler(fake, home).install(sample_spec())
            expected = (SAMPLES_DIR / f"{SAMPLE_NAME}.xml").read_bytes()
            self.assertEqual(xml_path.read_bytes(), expected)
        fake.assert_done()

    def test_install_uses_today_seam_not_monotonic_clock(self) -> None:
        """Monotonic uptime seconds in clock must never turn StartBoundary into 1970-01-01."""
        fake = FakeRunner(self, now=1234.5)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            xml_path = home / "AppData" / "Local" / "LocalAgents" / f"{SAMPLE_NAME}.xml"
            fake.expect(
                [SCHTASKS_EXE, "/Create", "/TN", TASK, "/XML", str(xml_path), "/F"], OK
            )
            fake.expect(QUERY, READY)
            _scheduler(fake, home, today=lambda: date(2026, 5, 19)).install(
                sample_spec()
            )
            xml = xml_path.read_text(encoding="utf-16")
        self.assertIn("<StartBoundary>2026-05-19T00:00:00</StartBoundary>", xml)
        self.assertNotIn("1970-01-01", xml)
        fake.assert_done()

    def test_keep_running_repeats_every_five_minutes(self) -> None:
        """The repeat, not restart-on-failure, is what brings a stopped tray back."""
        fake = FakeRunner(self)
        spec = JobSpec(
            name=SAMPLE_NAME,
            program=r"C:\Example\tray\tray.exe",
            arguments=("--tray",),
            description="Example tray",
            schedule=None,
            at_login=True,
            keep_running=True,
        )
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            xml_path = home / "AppData" / "Local" / "LocalAgents" / f"{SAMPLE_NAME}.xml"
            fake.expect(
                [SCHTASKS_EXE, "/Create", "/TN", TASK, "/XML", str(xml_path), "/F"], OK
            )
            fake.expect(QUERY, READY)
            _scheduler(fake, home).install(spec)
            xml = xml_path.read_bytes().decode("utf-16")
        self.assertIn("<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>", xml)
        self.assertIn("<Priority>5</Priority>", xml)
        self.assertIn("<LogonTrigger>", xml)
        self.assertIn("<StartBoundary>2026-01-05T00:00:00</StartBoundary>", xml)
        self.assertIn("<Interval>PT5M</Interval>", xml)
        self.assertIn(
            "<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>", xml
        )
        self.assertNotIn("<RestartOnFailure>", xml)
        self.assertIn("<LogonType>InteractiveToken</LogonType>", xml)
        self.assertIn(r"<UserId>EXAMPLE\user</UserId>", xml)
        fake.assert_done()

    def test_login_only_without_keep_running_gains_no_repeat(self) -> None:
        fake = FakeRunner(self)
        spec = JobSpec(
            name=SAMPLE_NAME,
            program=r"C:\Example\job.exe",
            arguments=(),
            description="Login job",
            schedule=None,
            at_login=True,
        )
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            xml_path = home / "AppData" / "Local" / "LocalAgents" / f"{SAMPLE_NAME}.xml"
            fake.expect(
                [SCHTASKS_EXE, "/Create", "/TN", TASK, "/XML", str(xml_path), "/F"], OK
            )
            fake.expect(QUERY, READY)
            _scheduler(fake, home).install(spec)
            xml = xml_path.read_bytes().decode("utf-16")
        self.assertIn("<LogonTrigger>", xml)
        self.assertNotIn("<TimeTrigger>", xml)
        self.assertNotIn("<Repetition>", xml)
        self.assertNotIn("<RestartOnFailure>", xml)
        fake.assert_done()

    def test_scheduled_only_does_not_require_logon_user(self) -> None:
        fake = FakeRunner(self)
        spec = JobSpec(
            name=SAMPLE_NAME,
            program=r"C:\Example\job.exe",
            arguments=(),
            description="Daily job",
            schedule=agent_scheduler.os_schedule_gen.DailySchedule(hour=3, minute=15),
            at_login=False,
        )
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            xml_path = home / "AppData" / "Local" / "LocalAgents" / f"{SAMPLE_NAME}.xml"
            fake.expect(
                [SCHTASKS_EXE, "/Create", "/TN", TASK, "/XML", str(xml_path), "/F"], OK
            )
            fake.expect(QUERY, READY)
            _scheduler(fake, home, environ={}).install(spec)
            xml = xml_path.read_bytes().decode("utf-16")
        self.assertIn("<ExecutionTimeLimit>PT10M</ExecutionTimeLimit>", xml)
        self.assertIn("<Priority>7</Priority>", xml)
        self.assertNotIn("<RestartOnFailure>", xml)
        self.assertNotIn("<LogonTrigger>", xml)
        self.assertIn("<StartBoundary>2026-01-05T03:15:00</StartBoundary>", xml)
        fake.assert_done()

    def test_custom_execution_limit_overrides_default_in_xml(self) -> None:
        for limit in ("PT4H", "PT0S"):
            with self.subTest(limit=limit):
                fake = FakeRunner(self)
                spec = JobSpec(
                    name=SAMPLE_NAME,
                    program=r"C:\Example\job.exe",
                    arguments=(),
                    description="Long job",
                    schedule=agent_scheduler.os_schedule_gen.DailySchedule(
                        hour=3, minute=15
                    ),
                    at_login=False,
                    execution_limit=limit,
                )
                with tempfile.TemporaryDirectory() as tmp:
                    home = Path(tmp)
                    xml_path = (
                        home
                        / "AppData"
                        / "Local"
                        / "LocalAgents"
                        / f"{SAMPLE_NAME}.xml"
                    )
                    fake.expect(
                        [
                            SCHTASKS_EXE,
                            "/Create",
                            "/TN",
                            TASK,
                            "/XML",
                            str(xml_path),
                            "/F",
                        ],
                        OK,
                    )
                    fake.expect(QUERY, READY)
                    _scheduler(fake, home, environ={}).install(spec)
                    xml = xml_path.read_bytes().decode("utf-16")
                self.assertIn(f"<ExecutionTimeLimit>{limit}</ExecutionTimeLimit>", xml)
                fake.assert_done()

    def test_non_empty_environment_raises_value_error(self) -> None:
        fake = FakeRunner(self)
        spec = JobSpec(
            name=SAMPLE_NAME,
            program=r"C:\Example\job.exe",
            arguments=(),
            description="Env job",
            schedule=None,
            at_login=True,
            environment={"FOO": "bar"},
        )
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "environment"):
                _scheduler(fake, Path(tmp)).install(spec)
        fake.assert_done()

    def test_missing_logon_user_wraps_as_scheduler_error(self) -> None:
        fake = FakeRunner(self)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SchedulerError):
                _scheduler(fake, Path(tmp), environ={}).install(sample_spec())
        fake.assert_done()

    def test_install_wraps_schtasks_error(self) -> None:
        fake = FakeRunner(self)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            xml_path = home / "AppData" / "Local" / "LocalAgents" / f"{SAMPLE_NAME}.xml"
            fake.expect(
                [SCHTASKS_EXE, "/Create", "/TN", TASK, "/XML", str(xml_path), "/F"],
                DENIED,
            )
            with self.assertRaises(SchedulerError):
                _scheduler(fake, home).install(sample_spec())
        fake.assert_done()


class SchtasksLifecycleTests(unittest.TestCase):
    """Uninstall, read, set_enabled, and start on the Task Scheduler backend."""

    def test_uninstall_confirms_absent_and_removes_xml(self) -> None:
        fake = FakeRunner(self)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            xml_path = home / "AppData" / "Local" / "LocalAgents" / f"{SAMPLE_NAME}.xml"
            xml_path.parent.mkdir(parents=True)
            xml_path.write_bytes(b"placeholder")
            fake.expect([SCHTASKS_EXE, "/Delete", "/TN", TASK, "/F"], OK)
            fake.expect(QUERY, ABSENT)
            _scheduler(fake, home).uninstall(SAMPLE_NAME)
            self.assertFalse(xml_path.exists())
        fake.assert_done()

    def test_uninstall_wraps_schtasks_error(self) -> None:
        fake = FakeRunner(self)
        with tempfile.TemporaryDirectory() as tmp:
            fake.expect(
                [SCHTASKS_EXE, "/Delete", "/TN", TASK, "/F"], OSError("missing")
            )
            with self.assertRaises(SchedulerError):
                _scheduler(fake, Path(tmp)).uninstall(SAMPLE_NAME)
        fake.assert_done()

    def test_read_maps_every_task_state_and_never_raises(self) -> None:
        cases = [
            (READY, JobReading(JobState.INSTALLED, False, "")),
            (DISABLED, JobReading(JobState.DISABLED, False, "")),
            (ABSENT, JobReading(JobState.ABSENT, False, "")),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            for answer, expected in cases:
                with self.subTest(expected=expected):
                    fake = FakeRunner(self)
                    fake.expect(QUERY, answer)
                    self.assertEqual(_scheduler(fake, home).read(SAMPLE_NAME), expected)
                    fake.assert_done()

            # Unknown from denied query
            fake = FakeRunner(self)
            fake.expect(QUERY, DENIED)
            unknown = _scheduler(fake, home).read(SAMPLE_NAME)
            self.assertEqual(unknown.state, JobState.UNKNOWN)
            self.assertIsNone(unknown.running)
            self.assertTrue(unknown.why)
            fake.assert_done()

            # Invalid name -> UNKNOWN, never raises
            bad = _scheduler(FakeRunner(self), home).read("../bad")
            self.assertEqual(bad.state, JobState.UNKNOWN)
            self.assertIsNone(bad.running)
            self.assertTrue(bad.why)

    def test_a_running_task_reads_its_switch_from_the_definition(self) -> None:
        """Task Scheduler lists a running task as Running even when it is switched off."""
        on = JobReading(JobState.INSTALLED, True, "")
        off = JobReading(JobState.DISABLED, True, "")
        for name, answer, expected in (
            ("off", SWITCHED_OFF, off),
            ("on", SWITCHED_ON, on),
            ("denied", DENIED, on),
            ("timed out", subprocess.TimeoutExpired(DEFINITION, 1), on),
            ("not runnable", OSError("no schtasks"), on),
        ):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                fake = FakeRunner(self)
                fake.expect(QUERY, RUNNING).expect(DEFINITION, answer)
                self.assertEqual(
                    _scheduler(fake, Path(tmp)).read(SAMPLE_NAME), expected
                )
                fake.assert_done()

    def test_set_enabled_and_start_confirm_and_wrap_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            # Disable
            fake = FakeRunner(self)
            fake.expect([SCHTASKS_EXE, "/Change", "/TN", TASK, "/DISABLE"], OK)
            fake.expect(QUERY, DISABLED)
            _scheduler(fake, home).set_enabled(SAMPLE_NAME, False)
            fake.assert_done()

            # Enable
            fake = FakeRunner(self)
            fake.expect([SCHTASKS_EXE, "/Change", "/TN", TASK, "/ENABLE"], OK)
            fake.expect(QUERY, READY)
            _scheduler(fake, home).set_enabled(SAMPLE_NAME, True)
            fake.assert_done()

            # set_enabled error
            fake = FakeRunner(self)
            fake.expect(
                [SCHTASKS_EXE, "/Change", "/TN", TASK, "/ENABLE"], OSError("missing")
            )
            with self.assertRaises(SchedulerError):
                _scheduler(fake, home).set_enabled(SAMPLE_NAME, True)
            fake.assert_done()

            # start
            fake = FakeRunner(self)
            fake.expect([SCHTASKS_EXE, "/Run", "/TN", TASK], OK)
            fake.expect(QUERY, RUNNING)
            _scheduler(fake, home).start(SAMPLE_NAME)
            fake.assert_done()

            # start error
            fake = FakeRunner(self)
            fake.expect([SCHTASKS_EXE, "/Run", "/TN", TASK], OSError("missing"))
            with self.assertRaises(SchedulerError):
                _scheduler(fake, home).start(SAMPLE_NAME)
            fake.assert_done()


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    unittest.main()
