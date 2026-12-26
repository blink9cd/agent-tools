r"""The usage_window_primer's Windows Task Scheduler backend, adapted over ``agent_scheduler``.

One task under ``\LocalAgents\local.usage-window-primer`` with two triggers: a time
trigger repeating every poll interval indefinitely, and a logon trigger, the twin of
launchd's ``RunAtLoad``. Its command is ``pythonw.exe`` beside the interpreter that ran
install, so a tick never flashes a console window.

All XML generation, ``schtasks`` invocation, CSV parsing, and act-then-confirm polling
are delegated to ``agent_scheduler`` and ``schtasks_agent``; this module adapts the
primer's ``Runner`` and ``SchedulerBackend`` contracts onto them.
"""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from pathlib import Path

# agent_scheduler, schtasks_agent, and os_schedule_gen, at one fixed place each: their
# folders directly under the repository root, as process_run places bounded_run, and for
# the same reason.
sys.path += [
    str(Path(__file__).resolve().parents[2] / name)
    for name in ("agent_scheduler", "schtasks_agent", "os_schedule_gen")
]

import agent_scheduler  # noqa: E402 - import follows the sys.path bootstrap above
import os_schedule_gen  # noqa: E402 - same bootstrap
import schtasks_agent  # noqa: E402 - same bootstrap
from process_run import (  # noqa: E402 - same bootstrap
    NOT_RUNNABLE_EXIT_CODE,
    TIMEOUT_EXIT_CODE,
    Runner,
)
from scheduler import (  # noqa: E402 - same bootstrap
    AgentError,
    InstallRequest,
    validate_poll_minutes,
)

#: The unified reverse-DNS label under ``\LocalAgents``.
JOB_NAME = "local.usage-window-primer"
#: The Task Scheduler path under ``\LocalAgents`` for this job.
TASK_NAME = agent_scheduler.task_path(JOB_NAME)
TASK_DESCRIPTION = (
    "Keeps a Claude usage window running: one tick every poll slot and one at logon."
)
SCHTASKS_TIMEOUT_SECONDS = schtasks_agent.SCHTASKS_TIMEOUT_S


def pythonw_beside(python: str, is_file: Callable[[Path], bool] = Path.is_file) -> str:
    """``pythonw.exe`` next to *python*; AgentError naming the problem if it is absent."""
    try:
        return schtasks_agent.pythonw_beside(python, is_file=is_file)
    except schtasks_agent.SchtasksError as error:
        raise AgentError(str(error)) from error


def schtasks_path(environ: Mapping[str, str]) -> str:
    r"""``%SYSTEMROOT%\System32\schtasks.exe``, from *environ*; non-local values fall back."""
    return schtasks_agent.schtasks_path(environ)


def _runner_to_run_cmd(run: Runner) -> agent_scheduler.RunCmd:
    """Adapt the primer's ``Runner`` seam to ``agent_scheduler.RunCmd``."""

    def _run_cmd(
        argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        cmd = list(argv)
        code, out, err = run(cmd, timeout, None, None)
        if code == TIMEOUT_EXIT_CODE:
            raise subprocess.TimeoutExpired(cmd, timeout, output=out, stderr=err)
        if code == NOT_RUNNABLE_EXIT_CODE:
            raise OSError(err or f"could not start {cmd[0]}")
        return subprocess.CompletedProcess(cmd, code, out, err)

    return _run_cmd


class TaskSchedulerBackend:
    """The Task Scheduler task as a `scheduler.SchedulerBackend`."""

    label = "Task Scheduler task"

    def __init__(
        self,
        run: Runner,
        environ: Mapping[str, str],
        *,
        home: Path | None = None,
        job_name: str = JOB_NAME,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        today: Callable[[], date] = date.today,
        is_file: Callable[[Path], bool] = Path.is_file,
    ) -> None:
        r"""Drive Task Scheduler through ``agent_scheduler`` over *run* and *environ*.

        Validates *job_name* at construction via ``agent_scheduler.task_path``, raising
        ``ValueError`` before any ``schtasks`` call if it is malformed.
        """
        agent_scheduler.task_path(job_name)
        resolved_home = home if home is not None else Path.home()
        self._home = resolved_home
        self._job_name = job_name
        self._is_file = is_file
        self._scheduler = agent_scheduler.select_scheduler(
            "win32",
            home=resolved_home,
            environ=environ,
            run=_runner_to_run_cmd(run),
            clock=clock,
            sleep=sleep,
            today=today,
        )

    def install(self, request: InstallRequest) -> None:
        """Write cached XML under LocalAgents, register the task, and confirm it."""
        validate_poll_minutes(request.poll_minutes)
        pythonw = pythonw_beside(request.python, is_file=self._is_file)
        job = agent_scheduler.JobSpec(
            name=self._job_name,
            program=pythonw,
            arguments=(
                request.script,
                "--mode",
                "tick",
                "--state-dir",
                str(request.state_dir),
            ),
            description=TASK_DESCRIPTION,
            schedule=os_schedule_gen.IntervalSchedule(minutes=request.poll_minutes),
            at_login=True,
            working_directory=str(request.state_dir),
        )
        try:
            self._scheduler.install(job)
        except agent_scheduler.SchedulerError as error:
            raise AgentError(str(error)) from error

    def uninstall(self) -> None:
        """Delete the task, confirm it is gone, and remove its cached XML."""
        try:
            self._scheduler.uninstall(self._job_name)
        except agent_scheduler.SchedulerError as error:
            raise AgentError(str(error)) from error

    def describe_state(self) -> str:
        """``registered (<Status>)``, ``not registered``, or ``unknown (<error>)``."""
        reading = self._scheduler.read(self._job_name)
        if reading.state is agent_scheduler.JobState.INSTALLED:
            return "registered (Running)" if reading.running else "registered (Ready)"
        if reading.state is agent_scheduler.JobState.DISABLED:
            return "registered (Disabled)"
        if reading.state is agent_scheduler.JobState.ABSENT:
            return "not registered"
        return f"unknown ({reading.why})"
