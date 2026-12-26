r"""The shared contract every per-platform job scheduler backend implements.

Why this exists
---------------
A tool that keeps a job running for its user (a tray at login, a collector on a timer)
should not care whether launchd or Windows Task Scheduler runs it. This module is the
one description of such a job (:class:`JobSpec`), of one read of its state
(:class:`JobReading`), and of what a backend offers (:class:`Scheduler`). The backends
themselves, and the function that picks one for the running platform, live beside it.

A :class:`JobSpec` refuses, at construction, every spec no backend could install as
asked: a name the schedule generators would refuse, a program that is not absolute on
either Windows or POSIX, a job that never runs (no schedule and not at login), a
``keep_running`` job on a schedule (keeping a program running has no meaning between
timed runs), a malformed ``execution_limit``, and an ``execution_limit`` combined with
``keep_running``. A refused spec never reaches a backend, so no backend repeats these
checks.

Every Task Scheduler task this contract installs is filed under one folder,
``\LocalAgents``, so a user can find them all in one place and a backend never touches
a task it did not create; :func:`task_path` is that mapping.

Entry point assumptions
-----------------------
Import-only: no CLI and no output. The schedule types and the name rules come from
``os_schedule_gen``, found by a bounded upward search from this file that looks for the
library in this file's own folder and its parent.
"""

from __future__ import annotations

import enum
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import Final, Protocol

#: The shared libraries this module reaches: schedules, launchd, and Task Scheduler.
_LIBRARIES: Final = ("os_schedule_gen", "launchd_agent", "schtasks_agent")
#: How many of this file's ancestors the search reads: its own folder and its parent.
#: Each library is a sibling of this module's folder both in the repository and in an
#: export, so the parent finds it; stopping there never reads above an export root.
_ANCESTORS_SEARCHED: Final = 2


def _nearest_library(name: str, start: Path) -> Path | None:
    """The nearest folder above *start* holding ``<name>.py``, if any.

    Each ancestor is tried as ``<ancestor>/<name>``, and only the first
    ``_ANCESTORS_SEARCHED`` ancestors are read.
    """
    for ancestor in list(start.parents)[:_ANCESTORS_SEARCHED]:
        folder = ancestor / name
        if (folder / f"{name}.py").is_file():
            return folder
    return None


sys.path += [
    str(folder)
    for name in _LIBRARIES
    for folder in [_nearest_library(name, Path(__file__).resolve())]
    if folder is not None
]
sys.path.append(str(Path(__file__).resolve().parent / "src"))

import launchd_agent  # noqa: E402 - import follows the sys.path bootstrap above
import os_schedule_gen  # noqa: E402 - import follows the sys.path bootstrap above
import schtasks_agent  # noqa: E402 - import follows the sys.path bootstrap above
from os_schedule_gen import Schedule  # noqa: E402 - same bootstrap
from sched_escape import refuse_bad_task_name  # noqa: E402 - same bootstrap

#: The Task Scheduler folder every task this contract installs is filed under.
TASK_FOLDER: Final = "LocalAgents"
#: Valid ISO 8601 duration with at least one component (e.g. ``PT4H``, ``PT0S``, ``P1D``).
#: Anchored with ``\Z`` and ``re.ASCII`` so trailing newlines and non-ASCII digits fail.
_ISO_DURATION_RE: Final = re.compile(
    r"^P(?:(?=\d+[YMWD]|\d*T)(?:\d+Y)?(?:\d+M)?(?:\d+W)?(?:\d+D)?"
    r"(?:T(?=\d)(?:\d+H)?(?:\d+M)?(?:\d+S)?)?)\Z",
    re.ASCII,
)
#: Runs one argv under a timeout in seconds and returns the completed process; the
#: same shape as ``launchd_agent.RunCmd``, so one runner serves every backend.
RunCmd = Callable[[Sequence[str], float], "subprocess.CompletedProcess[str]"]

__all__ = [
    "TASK_FOLDER",
    "JobReading",
    "JobSpec",
    "JobState",
    "RunCmd",
    "Schedule",
    "Scheduler",
    "SchedulerError",
    "SchedulerUnsupported",
    "os_schedule_gen",
    "select_scheduler",
    "task_path",
]


class SchedulerError(Exception):
    """The OS scheduler did not settle in the asked state."""


class SchedulerUnsupported(SchedulerError):
    """No scheduler backend exists for this platform."""


class JobState(enum.Enum):
    """What one read of the OS scheduler says about a job."""

    INSTALLED = "installed"
    DISABLED = "disabled"
    ABSENT = "absent"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class JobReading:
    """One read of a job: its state, whether it runs now, and why when unknown.

    The two are independent: a job switched off while it runs reads DISABLED and running.
    """

    state: JobState
    #: None when the scheduler cannot say.
    running: bool | None
    #: Empty unless ``state`` is UNKNOWN.
    why: str


def _is_absolute_anywhere(path: str) -> bool:
    """True when *path* is a local absolute Windows or POSIX path (rejects UNC)."""
    if path.startswith("\\\\") or path.startswith("//"):
        return False
    return PureWindowsPath(path).is_absolute() or PurePosixPath(path).is_absolute()


@dataclass(frozen=True)
class JobSpec:
    """One job a backend installs; ValueError at construction for one it cannot."""

    #: A reverse-DNS label, e.g. ``local.example.collector``.
    name: str
    #: The absolute executable the job runs.
    program: str
    arguments: tuple[str, ...]
    description: str
    #: An os_schedule_gen schedule; None runs at login only.
    schedule: Schedule | None
    at_login: bool
    #: A tray's policy: no time limit, and started again when it stops. launchd does so after a
    #: failure only; Task Scheduler within about five minutes, however the program stopped.
    keep_running: bool = False
    working_directory: str | None = None
    #: Where launchd writes stdout and stderr; Task Scheduler has no capture.
    log_dir: str | None = None
    #: Extra environment; the Windows backend refuses a non-empty one.
    environment: Mapping[str, str] = field(default_factory=dict)
    #: Optional ISO 8601 duration (e.g. ``"PT4H"``, ``"PT0S"``) for Windows Task
    #: Scheduler ``<ExecutionTimeLimit>``; refused when ``keep_running`` is True.
    execution_limit: str | None = None

    def __post_init__(self) -> None:
        """Refuse a spec no backend could install as asked."""
        os_schedule_gen.refuse_bad_name(self.name, what="name")
        if not _is_absolute_anywhere(self.program):
            raise ValueError(f"program must be an absolute path: {self.program!r}")
        if self.working_directory is not None and not _is_absolute_anywhere(
            self.working_directory
        ):
            raise ValueError(
                f"working_directory must be a local absolute path: "
                f"{self.working_directory!r}"
            )
        if self.log_dir is not None and not _is_absolute_anywhere(self.log_dir):
            raise ValueError(f"log_dir must be a local absolute path: {self.log_dir!r}")
        if self.schedule is None and not self.at_login:
            raise ValueError(
                f"job {self.name!r} never runs: it has no schedule and is not at login"
            )
        if self.keep_running and self.schedule is not None:
            raise ValueError(
                f"job {self.name!r} cannot keep_running on a schedule: "
                "only a job started at login is kept running"
            )
        if self.execution_limit is not None:
            if self.keep_running:
                raise ValueError(
                    f"job {self.name!r} cannot set execution_limit when keep_running is True: "
                    "keep_running jobs already have no time limit"
                )
            if not _ISO_DURATION_RE.match(self.execution_limit):
                raise ValueError(
                    f"execution_limit must be an ISO 8601 duration: {self.execution_limit!r}"
                )
        object.__setattr__(
            self, "environment", MappingProxyType(dict(self.environment))
        )


class Scheduler(Protocol):
    """What every per-platform backend offers; each change is confirmed by the OS."""

    #: How messages name a job here: ``launchd agent`` or ``Task Scheduler task``.
    label: str

    def install(self, spec: JobSpec) -> None:
        """Install or replace the job and confirm it installed."""

    def uninstall(self, name: str) -> None:
        """Remove the job and confirm it gone; already absent is success."""

    def read(self, name: str) -> JobReading:
        """One read of the job; never raises."""

    def set_enabled(self, name: str, enabled: bool) -> None:
        """Switch the job on or off and confirm the switch."""

    def start(self, name: str) -> None:
        """Run the job now and confirm it running."""


def task_path(name: str) -> str:
    r"""The Task Scheduler path for job *name*: ``\LocalAgents\<name>``.

    Raises ValueError for a name a :class:`JobSpec` would refuse; the joined path is
    then held to Task Scheduler's path shape as well, so the folder constant can never
    drift into a path the backend would hand over unchecked.
    """
    os_schedule_gen.refuse_bad_name(name, what="name")
    path = f"\\{TASK_FOLDER}\\{name}"
    refuse_bad_task_name(path)
    return path


def select_scheduler(
    platform: str,
    *,
    home: Path,
    environ: Mapping[str, str],
    run: RunCmd,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
    uid: int | None = None,
    today: Callable[[], date] = date.today,
) -> Scheduler:
    """Return the :class:`Scheduler` backend for *platform*, or raise SchedulerUnsupported.

    Routes strictly by the injected *platform* string (``"darwin"`` or ``"win32"``), never
    by ``sys.platform``, so every backend can be driven and tested from any host. *clock*
    is strictly for monotonic deadline polling; *today* supplies the calendar date for
    Windows Task Scheduler ``StartBoundary`` values and is ignored on ``"darwin"``.
    """
    from as_launchd import LaunchdScheduler, current_uid
    from as_schtasks import SchtasksScheduler

    if platform == "darwin":
        ctl = launchd_agent.Launchctl(
            run=run,
            uid=current_uid() if uid is None else uid,
            clock=clock,
            sleep=sleep,
        )
        return LaunchdScheduler(home=home, environ=environ, ctl=ctl)
    if platform == "win32":
        st_ctl = schtasks_agent.Schtasks(
            run=run,
            schtasks_exe=schtasks_agent.schtasks_path(environ),
            clock=clock,
            sleep=sleep,
        )
        return SchtasksScheduler(home=home, environ=environ, ctl=st_ctl, today=today)
    raise SchedulerUnsupported(f"no scheduler backend for platform {platform!r}")
