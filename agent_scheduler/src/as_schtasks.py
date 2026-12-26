r"""The Windows Task Scheduler backend for ``agent_scheduler``.

Why this exists
---------------
Turns a :class:`agent_scheduler.JobSpec` into Task Scheduler XML (via
``os_schedule_gen.render_task_xml``) and drives ``schtasks_agent`` for every lifecycle
verb, translating ``SchtasksError`` into :class:`agent_scheduler.SchedulerError`.

Entry point assumptions
-----------------------
Import-only and private to ``agent_scheduler``, which puts ``os_schedule_gen``,
``schtasks_agent`` and this ``src/`` directory on ``sys.path`` before importing this
module.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date, datetime, time
from pathlib import Path
from typing import Final

import os_schedule_gen
import schtasks_agent
from agent_scheduler import (
    TASK_FOLDER,
    JobReading,
    JobSpec,
    JobState,
    SchedulerError,
    task_path,
)

#: Human-readable backend name for status and error messages.
LABEL: Final = "Task Scheduler task"
#: Logon type for every user-session task this backend installs.
_LOGON_TYPE: Final = "InteractiveToken"
#: Policy for ``keep_running`` tasks (trays): no time limit, normal priority, and a repeat.
_KEEP_RUNNING_LIMIT: Final = "PT0S"
_KEEP_RUNNING_PRIORITY: Final = 5
#: The repeat brings the program back however it stopped, and ``IgnoreNew`` makes it do
#: nothing while the program runs. ``RestartOnFailure`` cannot do this job: it retries only
#: a program that could not start, not one that ran and then failed or was ended.
_KEEP_RUNNING_REPEAT_MINUTES: Final = 5
#: Policy for ordinary scheduled or one-shot tasks.
_DEFAULT_LIMIT: Final = "PT10M"
_DEFAULT_PRIORITY: Final = 7
#: Mapping from settled ``TaskState`` values to ``JobReading``. A running task reads so only
#: while its definition is on; :data:`_OFF_BUT_RUNNING` is the other case.
_STATE_MAP: Final[dict[schtasks_agent.TaskState, JobReading]] = {
    schtasks_agent.TaskState.READY: JobReading(JobState.INSTALLED, False, ""),
    schtasks_agent.TaskState.RUNNING: JobReading(JobState.INSTALLED, True, ""),
    schtasks_agent.TaskState.DISABLED: JobReading(JobState.DISABLED, False, ""),
    schtasks_agent.TaskState.ABSENT: JobReading(JobState.ABSENT, False, ""),
}
#: Switching a task off does not end it, and Task Scheduler lists it as Running until it ends.
_OFF_BUT_RUNNING: Final = JobReading(JobState.DISABLED, True, "")


def _render_xml(spec: JobSpec, *, start_date: date, user_id: str) -> str:
    """Render *spec* as Task Scheduler XML for *start_date* and *user_id*."""
    triggers: list[os_schedule_gen.TaskTrigger] = []
    if spec.schedule is not None:
        triggers.append(os_schedule_gen.trigger_for_schedule(spec.schedule, start_date))
    if spec.at_login:
        triggers.append(os_schedule_gen.AtLogon(user_id))
    if spec.keep_running:
        # Midnight of the start date, where trigger_for_schedule starts an interval too.
        midnight = datetime.combine(start_date, time.min)
        triggers.append(
            os_schedule_gen.RepeatEvery(_KEEP_RUNNING_REPEAT_MINUTES, midnight)
        )
    arguments = " ".join(os_schedule_gen.windows_word(arg) for arg in spec.arguments)
    limit = (
        _KEEP_RUNNING_LIMIT
        if spec.keep_running
        else (spec.execution_limit or _DEFAULT_LIMIT)
    )
    priority = _KEEP_RUNNING_PRIORITY if spec.keep_running else _DEFAULT_PRIORITY
    return os_schedule_gen.render_task_xml(
        task_name=task_path(spec.name),
        description=spec.description,
        triggers=triggers,
        logon_type=_LOGON_TYPE,
        command=spec.program,
        arguments=arguments,
        working_directory=spec.working_directory,
        execution_limit=limit,
        priority=priority,
    )


class SchtasksScheduler:
    """Windows Task Scheduler implementation of :class:`agent_scheduler.Scheduler`."""

    label: str = LABEL

    def __init__(
        self,
        *,
        home: Path,
        environ: Mapping[str, str],
        ctl: schtasks_agent.Schtasks,
        today: Callable[[], date] = date.today,
    ) -> None:
        """Bind this backend to *home*, *environ* (for logon user), *ctl*, and *today*."""
        self._home = home
        self._environ = environ
        self._ctl = ctl
        self._today = today

    def _xml_path(self, name: str) -> Path:
        """Where this backend writes the task XML under the injected *home*."""
        return self._home / "AppData" / "Local" / TASK_FOLDER / f"{name}.xml"

    def install(self, spec: JobSpec) -> None:
        """Render the XML for *spec*, register it, and confirm Task Scheduler has it."""
        if spec.environment:
            raise ValueError(
                f"job {spec.name!r} sets environment variables, which Task Scheduler does not support"
            )
        today = self._today()
        try:
            user_id = schtasks_agent.logon_user(self._environ) if spec.at_login else ""
            xml = _render_xml(spec, start_date=today, user_id=user_id)
            schtasks_agent.install_task(
                self._ctl,
                task_name=task_path(spec.name),
                xml=xml,
                xml_path=self._xml_path(spec.name),
            )
        except schtasks_agent.SchtasksError as error:
            raise SchedulerError(str(error)) from error

    def uninstall(self, name: str) -> None:
        """Delete *name*, confirm absent, and remove its cached XML file."""
        tn = task_path(name)
        try:
            schtasks_agent.uninstall_task(self._ctl, task_name=tn)
        except schtasks_agent.SchtasksError as error:
            raise SchedulerError(str(error)) from error
        self._xml_path(name).unlink(missing_ok=True)

    def read(self, name: str) -> JobReading:
        """Read *name* from Task Scheduler; never raises.

        A running task takes a second query for its switch. One that cannot be read counts
        as on.
        """
        try:
            tn = task_path(name)
        except ValueError as error:
            return JobReading(JobState.UNKNOWN, None, str(error))
        reading = schtasks_agent.read_task(self._ctl, tn)
        if (
            reading.state is schtasks_agent.TaskState.RUNNING
            and schtasks_agent.definition_is_off(self._ctl, tn)
        ):
            return _OFF_BUT_RUNNING
        return _STATE_MAP.get(
            reading.state, JobReading(JobState.UNKNOWN, None, reading.why)
        )

    def set_enabled(self, name: str, enabled: bool) -> None:
        """Enable or disable *name* in Task Scheduler and confirm the switch."""
        tn = task_path(name)
        try:
            schtasks_agent.set_task_enabled(self._ctl, task_name=tn, enabled=enabled)
        except schtasks_agent.SchtasksError as error:
            raise SchedulerError(str(error)) from error

    def start(self, name: str) -> None:
        """Run *name* now and confirm Task Scheduler reports it running."""
        tn = task_path(name)
        try:
            schtasks_agent.run_task(self._ctl, task_name=tn)
        except schtasks_agent.SchtasksError as error:
            raise SchedulerError(str(error)) from error
