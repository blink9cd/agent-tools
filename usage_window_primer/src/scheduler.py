"""The one interface the usage_window_primer's CLI drives a scheduler through, and what it shares.

``usage_window_primer.py`` never names a scheduler: it asks `select_backend` for the one this
platform uses and calls only the `SchedulerBackend` methods. Every backend raises the
shared `AgentError` when the scheduler does not end up in the state it was asked for,
and checks the poll interval with the shared `validate_poll_minutes`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from process_run import Runner

MINUTES_PER_HOUR = 60
# The state directory's name under the home folder: the default everywhere but Windows.
HOME_STATE_DIRNAME = ".usage_window_primer"
# Its name under %LOCALAPPDATA%, where Windows tools keep per-user state; a dot folder
# in the profile root is not hidden in Explorer.
LOCAL_APP_DATA_STATE_DIRNAME = "usage_window_primer"
LOCAL_APP_DATA_VARIABLE = "LOCALAPPDATA"


class AgentError(Exception):
    """The scheduler did not end up in the state a command asked for."""


class InstallRefused(AgentError):
    """The install was refused before anything was scheduled: the CLI exits 2 on it."""


#: launchd's launcher seam: (python, script, script arguments) to the agent's
#: launcher-form ProgramArguments, or None for the direct form. Raises InstallRefused when
#: a launcher is present but not healthy.
LauncherProgram = Callable[[str, str, Sequence[str]], "list[str] | None"]


@dataclass(frozen=True)
class InstallRequest:
    """What a backend needs to schedule a tick: the command and how often to run it."""

    python: str
    """The interpreter that ran install (``sys.executable``)."""
    script: str
    """The absolute path of usage_window_primer.py."""
    state_dir: Path
    """The absolute state directory every tick is pointed at."""
    poll_minutes: int


class SchedulerBackend(Protocol):
    """A scheduler that runs ``--mode tick`` on every poll slot."""

    label: str
    """How ``status`` and the install messages name the job, e.g. ``launchd agent``."""

    def install(self, request: InstallRequest) -> None:
        """Schedule the tick and confirm the scheduler has it; raise AgentError if not."""
        ...

    def uninstall(self) -> None:
        """Remove the job and confirm it is gone; raise AgentError if not."""
        ...

    def describe_state(self) -> str:
        """The job's state as ``status`` prints it. Never raises."""
        ...


def validate_poll_minutes(poll_minutes: int) -> None:
    """Raise ValueError unless *poll_minutes* divides 60.

    Both backends share the rule: launchd's calendar entries repeat every hour, so any
    other interval would leave an uneven gap at the top of each hour.
    """
    if poll_minutes < 1 or MINUTES_PER_HOUR % poll_minutes != 0:
        raise ValueError(
            f"--poll-minutes must divide {MINUTES_PER_HOUR} evenly, got {poll_minutes}"
        )


def default_state_dir(home: Path, environ: Mapping[str, str], platform: str) -> Path:
    """%LOCALAPPDATA%/usage_window_primer on win32 when it is set, else home/.usage_window_primer.

    An empty LOCALAPPDATA counts as unset: ``Path("")`` would put the state in the
    working directory, which a scheduled tick does not share with the install.
    """
    local_app_data = environ.get(LOCAL_APP_DATA_VARIABLE, "")
    if platform == "win32" and local_app_data:
        return Path(local_app_data) / LOCAL_APP_DATA_STATE_DIRNAME
    return home / HOME_STATE_DIRNAME


def live_tray_layout() -> Path | None:
    """launch_agent's LIVE_TRAY_LAYOUT, the tray app's layout.json, for the production seams."""
    # Imported on call, as select_backend imports its backends, so --help and the modes
    # that build no backend never load launch_agent.
    from launch_agent import LIVE_TRAY_LAYOUT

    return LIVE_TRAY_LAYOUT


def live_launcher() -> LauncherProgram | None:
    """launch_agent's live launcher seam, for the CLI's production seams."""
    # Imported on call, as select_backend imports its backends, so --help and the modes
    # that build no backend never load launch_agent.
    from launch_agent import live_launcher_program

    return live_launcher_program


def select_backend(
    platform: str,
    *,
    run: Runner,
    home: Path,
    environ: Mapping[str, str],
    tray_layout: Path | None = None,
    launcher: LauncherProgram | None = None,
) -> SchedulerBackend:
    """The backend for *platform*: Task Scheduler on win32, launchd everywhere else.

    *home* places launchd's plist and Task Scheduler's cached XML; *environ* names the
    Task Scheduler logon user; *tray_layout* names the app launchd's plist names, and
    *launcher* which program it runs; None reads none and keeps the direct form. Task
    Scheduler takes neither.
    """
    # Both backends are imported here rather than at the top: each imports this module's
    # AgentError, InstallRequest, and validate_poll_minutes, so a top-level import would
    # be circular.
    # The branch tests the injected *platform*, not the host's sys.platform, so the
    # win32 install test reaches it on every host.
    if platform == "win32":
        from task_agent import TaskSchedulerBackend

        return TaskSchedulerBackend(run, environ, home=home)
    from launch_agent import LaunchdBackend

    return LaunchdBackend(run, home, tray_layout=tray_layout, launcher=launcher)
