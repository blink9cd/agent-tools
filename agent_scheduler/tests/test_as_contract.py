#!/usr/bin/env python3
"""Contract tests for ``agent_scheduler``: shared types, ``task_path``, and ``select_scheduler``."""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import FrozenInstanceError
from datetime import date
from pathlib import Path

from _as_fixtures import (
    SAMPLE_ENVIRON,
    SAMPLE_NAME,
    SCHTASKS_EXE,
    FakeRunner,
    sample_spec,
)

import agent_scheduler
from agent_scheduler import JobReading, JobSpec, JobState

ABS_PROGRAM = r"C:\Example\tray\tray.exe"
POSIX_PROGRAM = "/Applications/Example.app/Contents/MacOS/example"
GOOD_NAME = "local.example.job"


def _spec(
    *,
    name: str = GOOD_NAME,
    program: str = ABS_PROGRAM,
    schedule: agent_scheduler.Schedule | None = None,
    at_login: bool = True,
    keep_running: bool = False,
    execution_limit: str | None = None,
) -> JobSpec:
    """A valid at-login spec with optional overrides."""
    return JobSpec(
        name=name,
        program=program,
        arguments=(),
        description="d",
        schedule=schedule,
        at_login=at_login,
        keep_running=keep_running,
        execution_limit=execution_limit,
    )


class TaskPathTests(unittest.TestCase):
    """``task_path`` files every label under one Task Scheduler folder."""

    def test_task_path_files_the_label_under_one_folder(self) -> None:
        self.assertEqual(
            agent_scheduler.task_path("local.example.tray"),
            r"\LocalAgents\local.example.tray",
        )

    def test_task_path_refuses_a_name_no_task_path_can_hold(self) -> None:
        for bad in ("", "a b", "..", "x\\y"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                agent_scheduler.task_path(bad)


class JobSpecTests(unittest.TestCase):
    """``JobSpec`` refuses every spec no backend could install as asked."""

    def test_job_spec_refuses_a_bad_name(self) -> None:
        for bad in ("", "a b", "..", "x/y"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                _spec(name=bad)

    def test_job_spec_refuses_a_job_that_never_runs(self) -> None:
        with self.assertRaisesRegex(ValueError, "never runs"):
            _spec(at_login=False)

    def test_job_spec_refuses_a_relative_program(self) -> None:
        for relative in ("tray.exe", r"Example\tray.exe", "bin/example", ""):
            with self.subTest(program=relative):
                with self.assertRaisesRegex(ValueError, "absolute"):
                    _spec(program=relative)

    def test_job_spec_accepts_an_absolute_program_on_either_platform(self) -> None:
        for program in (ABS_PROGRAM, POSIX_PROGRAM):
            with self.subTest(program=program):
                self.assertEqual(_spec(program=program).program, program)

    def test_job_spec_refuses_keep_running_with_a_schedule(self) -> None:
        daily = agent_scheduler.os_schedule_gen.DailySchedule(hour=3, minute=0)
        with self.assertRaisesRegex(ValueError, "keep_running"):
            _spec(schedule=daily, keep_running=True)

    def test_job_spec_accepts_a_scheduled_job_off_login(self) -> None:
        daily = agent_scheduler.os_schedule_gen.DailySchedule(hour=3, minute=0)
        spec = _spec(schedule=daily, at_login=False)
        self.assertEqual(spec.schedule, daily)
        self.assertFalse(spec.keep_running)

    def test_job_spec_defaults_and_freezes(self) -> None:
        spec = _spec(keep_running=True)
        self.assertIsNone(spec.working_directory)
        self.assertIsNone(spec.log_dir)
        self.assertIsNone(spec.execution_limit)
        self.assertEqual(dict(spec.environment), {})
        with self.assertRaises(FrozenInstanceError):
            spec.name = "other"  # type: ignore[misc]  # proving the freeze

    def test_job_spec_accepts_valid_iso8601_execution_limits(self) -> None:
        for limit in ("PT4H", "PT0S", "P1D", "P1DT2H30M", "P1Y2M3W4DT5H6M7S"):
            with self.subTest(limit=limit):
                spec = _spec(execution_limit=limit)
                self.assertEqual(spec.execution_limit, limit)

    def test_job_spec_refuses_invalid_execution_limits(self) -> None:
        bad_limits = (
            "",
            "10m",
            "P",
            "PT",
            "P1DT",
            "PT-1H",
            "PT1H\n",
            " P1D",
            "P1D ",
            "PT4H30",
        )
        for bad in bad_limits:
            with self.subTest(limit=bad), self.assertRaises(ValueError):
                _spec(execution_limit=bad)

    def test_job_spec_refuses_execution_limit_with_keep_running(self) -> None:
        with self.assertRaisesRegex(ValueError, "keep_running"):
            _spec(keep_running=True, execution_limit="PT4H")

    def test_job_spec_rejects_unc_and_relative_dirs_and_snapshots_env(self) -> None:
        for bad in ("rel/dir", r"\\server\share\dir", "//server/share/dir"):
            with self.subTest(field="working_directory", bad=bad):
                with self.assertRaises(ValueError):
                    JobSpec(
                        name=GOOD_NAME,
                        program=ABS_PROGRAM,
                        arguments=(),
                        description="d",
                        schedule=None,
                        at_login=True,
                        working_directory=bad,
                    )
            with self.subTest(field="log_dir", bad=bad):
                with self.assertRaises(ValueError):
                    JobSpec(
                        name=GOOD_NAME,
                        program=ABS_PROGRAM,
                        arguments=(),
                        description="d",
                        schedule=None,
                        at_login=True,
                        log_dir=bad,
                    )
        for unc_prog in (r"\\server\share\app.exe", "//server/share/app"):
            with self.subTest(program=unc_prog), self.assertRaises(ValueError):
                _spec(program=unc_prog)
        caller_env = {"A": "1"}
        spec = JobSpec(
            name=GOOD_NAME,
            program=ABS_PROGRAM,
            arguments=(),
            description="d",
            schedule=None,
            at_login=True,
            environment=caller_env,
        )
        caller_env["A"] = "mutated"
        self.assertEqual(spec.environment["A"], "1")
        with self.assertRaises(TypeError):
            spec.environment["B"] = "2"  # type: ignore[index]  # proving read-only proxy


class LibrarySearchTests(unittest.TestCase):
    """The bounded search for a shared library beside this folder."""

    def test_a_library_no_ancestor_holds_is_not_found(self) -> None:
        found = agent_scheduler._nearest_library(
            "no_such_library", Path(__file__).resolve()
        )
        self.assertIsNone(found)


class JobReadingTests(unittest.TestCase):
    """``JobReading`` and ``JobState`` carry one read of a job unchanged."""

    def test_job_reading_round_trips_through_its_values(self) -> None:
        reading = JobReading(state=JobState.UNKNOWN, running=None, why="timed out")
        again = JobReading(
            state=JobState(reading.state.value),
            running=reading.running,
            why=reading.why,
        )
        self.assertEqual(again, reading)

    def test_job_state_values_are_the_contract_words(self) -> None:
        self.assertEqual(
            [state.value for state in JobState],
            ["installed", "disabled", "absent", "unknown"],
        )

    def test_scheduler_unsupported_is_a_scheduler_error(self) -> None:
        self.assertTrue(
            issubclass(
                agent_scheduler.SchedulerUnsupported, agent_scheduler.SchedulerError
            )
        )


class SelectSchedulerTests(unittest.TestCase):
    """``select_scheduler`` routes by the injected platform string, not ``sys.platform``."""

    def test_selects_launchd_for_darwin_and_schtasks_for_win32(self) -> None:
        fake = FakeRunner(self)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            darwin = agent_scheduler.select_scheduler(
                "darwin",
                home=home,
                environ=SAMPLE_ENVIRON,
                run=fake.run,
                clock=fake.clock,
                sleep=fake.sleep,
            )
            win32 = agent_scheduler.select_scheduler(
                "win32",
                home=home,
                environ=SAMPLE_ENVIRON,
                run=fake.run,
                clock=fake.clock,
                sleep=fake.sleep,
            )
        self.assertEqual(darwin.label, "launchd agent")
        self.assertEqual(win32.label, "Task Scheduler task")

    def test_select_scheduler_forwards_today_to_win32_and_ignores_it_on_darwin(
        self,
    ) -> None:
        fake_win = FakeRunner(self, now=1234.5)
        fake_mac = FakeRunner(self)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            darwin = agent_scheduler.select_scheduler(
                "darwin",
                home=home,
                environ=SAMPLE_ENVIRON,
                run=fake_mac.run,
                clock=fake_mac.clock,
                sleep=fake_mac.sleep,
                today=lambda: date(2026, 5, 19),
            )
            self.assertEqual(darwin.label, "launchd agent")

            task = agent_scheduler.task_path(SAMPLE_NAME)
            xml_path = home / "AppData" / "Local" / "LocalAgents" / f"{SAMPLE_NAME}.xml"
            fake_win.expect(
                [SCHTASKS_EXE, "/Create", "/TN", task, "/XML", str(xml_path), "/F"],
                (0, "SUCCESS: done.\r\n", ""),
            )
            fake_win.expect(
                [SCHTASKS_EXE, "/Query", "/TN", task, "/FO", "CSV", "/NH"],
                (0, f'"{task}","N/A","Ready"\r\n', ""),
            )
            win32 = agent_scheduler.select_scheduler(
                "win32",
                home=home,
                environ=SAMPLE_ENVIRON,
                run=fake_win.run,
                clock=fake_win.clock,
                sleep=fake_win.sleep,
                today=lambda: date(2026, 5, 19),
            )
            win32.install(sample_spec())
            xml = xml_path.read_text(encoding="utf-16")
        self.assertIn("<StartBoundary>2026-05-19T00:00:00</StartBoundary>", xml)
        fake_win.assert_done()

    def test_unsupported_platform_raises_scheduler_unsupported(self) -> None:
        fake = FakeRunner(self)
        with tempfile.TemporaryDirectory() as tmp:
            for platform in ("linux", "freebsd", ""):
                with (
                    self.subTest(platform=platform),
                    self.assertRaises(agent_scheduler.SchedulerUnsupported),
                ):
                    agent_scheduler.select_scheduler(
                        platform,
                        home=Path(tmp),
                        environ=SAMPLE_ENVIRON,
                        run=fake.run,
                        clock=fake.clock,
                        sleep=fake.sleep,
                    )


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    unittest.main()
