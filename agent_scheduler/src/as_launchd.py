"""The macOS launchd backend for ``agent_scheduler``.

Why this exists
---------------
Turns a :class:`agent_scheduler.JobSpec` into a LaunchAgent plist (via ``os_schedule_gen``
for scheduled jobs, or ``launchd_agent.build_keepalive_plist`` for login-only and
``keep_running`` jobs) and drives ``launchd_agent`` for every lifecycle verb, translating
``LaunchdError`` into :class:`agent_scheduler.SchedulerError`.

Entry point assumptions
-----------------------
Import-only and private to ``agent_scheduler``, which puts ``os_schedule_gen``,
``launchd_agent`` and this ``src/`` directory on ``sys.path`` before importing this module.
"""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath
from typing import Final

import launchd_agent
import os_schedule_gen
from agent_scheduler import JobReading, JobSpec, JobState, SchedulerError

#: Human-readable backend name for status and error messages.
LABEL: Final = "launchd agent"
#: Fallback stdout/stderr target for keepalive plists when ``log_dir`` is omitted.
_DEV_NULL: Final = "/dev/null"
_ENV_KEY: Final = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]*\Z")
_DYLD_PREFIX: Final = "DYLD_"


def _validate_environment(environment: Mapping[str, str]) -> None:
    """Refuse malformed keys, ``DYLD_*`` loader overrides, and control chars."""
    for key, value in environment.items():
        if _ENV_KEY.fullmatch(key) is None:
            raise ValueError(f"invalid environment variable name: {key!r}")
        if key.upper().startswith(_DYLD_PREFIX):
            raise ValueError(
                f"environment variable {key!r} is not allowed in a LaunchAgent plist"
            )
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
            raise ValueError(
                f"environment variable {key!r} value must not contain control characters"
            )


def current_uid() -> int:  # pragma: no cover - real host seam
    """The process uid on POSIX, or 0 on a host without ``os.getuid``."""
    getuid: Callable[[], int] | None = getattr(os, "getuid", None)
    return getuid() if getuid is not None else 0


def _log_paths(spec: JobSpec) -> tuple[str, str] | None:
    """Stdout and stderr paths under ``spec.log_dir``, or None when omitted."""
    if spec.log_dir is None:
        return None
    base = PurePosixPath(spec.log_dir)
    return (str(base / f"{spec.name}.out.log"), str(base / f"{spec.name}.err.log"))


def render_launchd_plist(spec: JobSpec, *, path_value: str) -> bytes:
    """Render *spec* as LaunchAgent plist bytes for *path_value*."""
    _validate_environment(spec.environment)
    logs = _log_paths(spec)
    if spec.schedule is not None:
        return os_schedule_gen.build_launchd_plist(
            spec.schedule,
            spec.program,
            None,
            None,
            path_value,
            label=spec.name,
            args=spec.arguments,
            run_at_load=spec.at_login,
            working_directory=spec.working_directory,
            log_paths=logs,
            environment=spec.environment,
        )
    work_dir = (
        spec.working_directory
        if spec.working_directory is not None
        else str(PurePosixPath(spec.program).parent)
    )
    keep_logs = logs if logs is not None else (_DEV_NULL, _DEV_NULL)
    keep_alive: launchd_agent.KeepAlivePolicy = (
        launchd_agent.RESTART_AFTER_FAILURE if spec.keep_running else False
    )
    process_type = (
        launchd_agent.PROCESS_TYPE_INTERACTIVE
        if spec.keep_running
        else launchd_agent.PROCESS_TYPE_STANDARD
    )
    return launchd_agent.build_keepalive_plist(
        label=spec.name,
        program_arguments=(spec.program, *spec.arguments),
        working_directory=work_dir,
        log_paths=keep_logs,
        path_value=path_value,
        keep_alive=keep_alive,
        process_type=process_type,
        environment=spec.environment,
    )


def _run_kickstart(
    ctl: launchd_agent.Launchctl, argv: list[str], name: str
) -> str | None:
    """Run ``launchctl kickstart``; return a failure/timeout note or None when clean."""
    try:
        done = ctl.run(argv, launchd_agent.LAUNCHCTL_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return (
            f"launchctl kickstart timed out after "
            f"{launchd_agent.LAUNCHCTL_TIMEOUT_S:g} s"
        )
    except OSError as error:
        raise SchedulerError(
            f"{name}: could not run launchctl kickstart: {error}"
        ) from error
    if done.returncode == 0:
        return None
    lines = (done.stderr.strip() or done.stdout.strip()).splitlines()
    first = lines[0] if lines else ""
    return f"launchctl kickstart failed (exit {done.returncode}): {first}"


def _wait_running(
    ctl: launchd_agent.Launchctl,
    name: str,
    failure: str | None,
    deadline_s: float = launchd_agent.DEFAULT_DEADLINE_S,
) -> None:
    """Poll ``launchctl print`` until *name* is loaded and running, or raise."""
    deadline = ctl.clock() + deadline_s
    while True:
        reading = launchd_agent.print_service(ctl, name)
        if (
            reading.state is launchd_agent.AgentState.LOADED
            and launchd_agent.print_fields(reading.stdout).state == "running"
        ):
            return
        if reading.state is launchd_agent.AgentState.ABSENT:
            msg = f"{name}: launchd agent is not loaded"
            raise SchedulerError(f"{msg}; {failure}" if failure else msg)
        if reading.state is launchd_agent.AgentState.UNKNOWN:
            msg = f"{name}: launchctl print answered unknown ({reading.why})"
            raise SchedulerError(f"{msg}; {failure}" if failure else msg)
        if ctl.clock() >= deadline:
            msg = f"{name}: never read running after {deadline_s:g} s"
            raise SchedulerError(f"{msg}; {failure}" if failure else msg)
        ctl.sleep(launchd_agent.POLL_S)


class LaunchdScheduler:
    """macOS launchd implementation of :class:`agent_scheduler.Scheduler`."""

    label: str = LABEL

    def __init__(
        self,
        *,
        home: Path,
        environ: Mapping[str, str],
        ctl: launchd_agent.Launchctl,
    ) -> None:
        """Bind this backend to *home*, *environ* (for ``PATH``), and *ctl*."""
        self._home = home
        self._path_value = environ.get("PATH", "")
        self._ctl = ctl

    def install(self, spec: JobSpec) -> None:
        """Render the plist for *spec*, install it, and confirm launchd loaded it."""
        plist = render_launchd_plist(spec, path_value=self._path_value)
        plist_path = os_schedule_gen.launchd_plist_path(self._home, spec.name)
        try:
            launchd_agent.install_agent(
                self._ctl, label=spec.name, plist_path=plist_path, plist=plist
            )
        except launchd_agent.LaunchdError as error:
            raise SchedulerError(str(error)) from error

    def uninstall(self, name: str) -> None:
        """Unload *name*, confirm absent, and delete its plist."""
        plist_path = os_schedule_gen.launchd_plist_path(self._home, name)
        try:
            launchd_agent.uninstall_agent(self._ctl, label=name, plist_path=plist_path)
        except launchd_agent.LaunchdError as error:
            raise SchedulerError(str(error)) from error

    def read(self, name: str) -> JobReading:
        """Read *name* from launchd and its override table; never raises."""
        try:
            plist_path = os_schedule_gen.launchd_plist_path(self._home, name)
        except ValueError as error:
            return JobReading(JobState.UNKNOWN, None, str(error))
        reading = launchd_agent.print_service(self._ctl, name)
        if reading.state is launchd_agent.AgentState.LOADED:
            state_text = launchd_agent.print_fields(reading.stdout).state
            running: bool | None = (
                None if state_text is None else state_text == "running"
            )
            return JobReading(JobState.INSTALLED, running, "")
        if reading.state is launchd_agent.AgentState.UNKNOWN:
            return JobReading(JobState.UNKNOWN, None, reading.why)
        if not plist_path.is_symlink() and plist_path.is_file():
            try:
                disabled = launchd_agent.is_disabled(self._ctl, name)
            except launchd_agent.LaunchdError as error:
                return JobReading(JobState.UNKNOWN, None, str(error))
            if disabled:
                return JobReading(JobState.DISABLED, False, "")
        return JobReading(JobState.ABSENT, False, "")

    def set_enabled(self, name: str, enabled: bool) -> None:
        """Enable or disable *name* in launchd and confirm the switch."""
        plist_path = os_schedule_gen.launchd_plist_path(self._home, name)
        try:
            if enabled:
                launchd_agent.enable_agent(self._ctl, label=name, plist_path=plist_path)
            else:
                launchd_agent.disable_agent(self._ctl, label=name)
        except launchd_agent.LaunchdError as error:
            raise SchedulerError(str(error)) from error

    def start(self, name: str) -> None:
        """Kickstart *name* now and poll until launchd reports it running."""
        argv = launchd_agent.kickstart_argv(self._ctl.uid, name)
        failure = _run_kickstart(self._ctl, argv, name)
        _wait_running(self._ctl, name, failure)
