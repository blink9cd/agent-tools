"""Preflight and health checks for ``usage_window_primer --mode doctor``.

Checks prerequisites (Python runtime floor), state directory permissions, ``config.json``
validity, ``state.json`` readability, scheduler registration, and the CLI binary of each
target that is pinged or whose usage is shown. Produces a structured `DoctorReport` rendered as either a
human-readable table or JSON (consumed by the menu-bar app's in-app Doctor view).
"""

from __future__ import annotations

import json
import os
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from check_gap import count_after_gap
from install_checks import batch_shim_problem, store_alias_problem
from ping_output import OUTCOME_SIGNED_OUT
from scheduler import SchedulerBackend
from slow_rule import is_slow_overdue, is_streak
from state_dir_guard import state_dir_problem
from state_store import (
    CONFIG_FILENAME,
    EMPTY_STATE,
    STATE_FILENAME,
    TARGET_IDS,
    PrimerConfig,
    PrimerState,
    StoreError,
    load_config,
    load_state,
)
from target_names import display_names
from tick_runner import TARGET_EXECUTABLES

STATUS_OK = "ok"
STATUS_WARN = "warn"
STATUS_FAIL = "fail"
_MIN_PYTHON = (3, 12)
ACTION_RESET_CONFIG = "reset_config"
ACTION_MOVE_STATE_ASIDE = "move_state_aside"
ACTION_ENABLE_AGENT = "enable_agent"
ACTION_OPEN_SETTINGS_EDITOR = "open_settings_editor"
ACTION_APPLY_SCHEDULE = "apply_schedule"
ACTION_OPEN_STATE_DIR = "open_state_dir"
ACTION_PING_NOW = "ping_now"


@dataclass(frozen=True)
class DoctorCheck:
    """One preflight check outcome."""

    id: str
    label: str
    status: str
    detail: str
    fix: str | None = None
    action_id: str | None = None

    def to_dict(self) -> dict[str, str | None]:
        """Serialize this check to a JSON-compatible dictionary."""
        return {
            "id": self.id,
            "label": self.label,
            "status": self.status,
            "detail": self.detail,
            "fix": self.fix,
            "action_id": self.action_id,
        }


@dataclass(frozen=True)
class DoctorReport:
    """Combined preflight report across all doctor checks."""

    checks: tuple[DoctorCheck, ...]
    overall: str
    healthy: bool

    def to_dict(self) -> dict[str, object]:
        """Serialize the report to a JSON-compatible dictionary."""
        return {
            "overall": self.overall,
            "healthy": self.healthy,
            "checks": [check.to_dict() for check in self.checks],
        }


def _check_python(version_info: tuple[int, int]) -> DoctorCheck:
    """Verify the Python runtime meets the 3.12 floor."""
    found = f"{version_info[0]}.{version_info[1]}"
    if version_info >= _MIN_PYTHON:
        return DoctorCheck("python", "Python runtime", STATUS_OK, f"Python {found}")
    return DoctorCheck(
        "python",
        "Python runtime",
        STATUS_FAIL,
        f"Python {found} is below required 3.12",
        "Install Python 3.12 or newer, then reopen Primer Settings and choose Install.",
    )


def _check_state_dir(
    state_dir: Path, *, posix: bool, euid: Callable[[], int]
) -> DoctorCheck:
    """Check state directory existence, ownership, symlink safety, and permissions."""
    problem = state_dir_problem(state_dir, posix=posix, euid=euid)
    if problem is not None:
        return DoctorCheck(
            "state_dir",
            "State directory",
            STATUS_FAIL,
            problem,
            f"Open the state folder and fix permissions or ownership (mode 0700, owned by you): {state_dir}.",
            ACTION_OPEN_STATE_DIR,
        )
    try:
        info = state_dir.stat()
    except FileNotFoundError:
        return DoctorCheck(
            "state_dir",
            "State directory",
            STATUS_WARN,
            f"{state_dir} does not exist yet",
            "Use Reset Settings to create the state folder and default settings.",
            ACTION_RESET_CONFIG,
        )
    except OSError as exc:
        return DoctorCheck(
            "state_dir",
            "State directory",
            STATUS_FAIL,
            f"cannot inspect {state_dir}: {exc}",
            f"Open the state folder's parent and check permissions on {state_dir}.",
            ACTION_OPEN_STATE_DIR,
        )
    if not stat.S_ISDIR(info.st_mode):
        return DoctorCheck(
            "state_dir",
            "State directory",
            STATUS_FAIL,
            f"{state_dir} is not a directory",
            f"Remove or rename the non-directory at {state_dir}, then run Doctor again.",
            ACTION_OPEN_STATE_DIR,
        )
    return DoctorCheck("state_dir", "State directory", STATUS_OK, str(state_dir))


def _check_config(state_dir: Path) -> tuple[DoctorCheck, PrimerConfig | None]:
    """Load and validate ``config.json``."""
    try:
        config = load_config(state_dir)
    except StoreError as exc:
        return (
            DoctorCheck(
                "config",
                "Configuration",
                STATUS_FAIL,
                str(exc),
                "Use Reset Settings to keep the unreadable file under a dated name and write defaults.",
                ACTION_RESET_CONFIG,
            ),
            None,
        )
    if config is None:
        return (
            DoctorCheck(
                "config",
                "Configuration",
                STATUS_FAIL,
                f"no {CONFIG_FILENAME} in {state_dir}",
                "Use Reset Settings to write default settings, or install in Primer Settings.",
                ACTION_RESET_CONFIG,
            ),
            None,
        )
    pinged = [tid for tid in TARGET_IDS if config.targets[tid].enabled]
    shown = [tid for tid in TARGET_IDS if config.targets[tid].show_usage]
    summary = (
        f"poll every {config.poll_minutes}m; pings: {', '.join(pinged) or 'none'}; "
        f"usage: {', '.join(shown) or 'none'}"
    )
    return DoctorCheck("config", "Configuration", STATUS_OK, summary), config


def _check_state(state_dir: Path) -> tuple[DoctorCheck, PrimerState]:
    """Check that ``state.json`` is absent or valid; a corrupt one reads as empty."""
    try:
        state = load_state(state_dir)
    except StoreError as exc:
        check = DoctorCheck(
            "state",
            "State file",
            STATUS_FAIL,
            str(exc),
            f"Use Move Aside to keep the unreadable {STATE_FILENAME} under a dated name and start clean.",
            ACTION_MOVE_STATE_ASIDE,
        )
        return check, EMPTY_STATE
    # os.path.exists, not Path.exists: before Python 3.14 the latter raises on a path it may
    # not read, and a doctor reports a problem rather than stopping at one.
    detail = (
        "valid"
        if os.path.exists(state_dir / STATE_FILENAME)
        else "not created yet (will initialize on first tick)"
    )
    return DoctorCheck("state", "State file", STATUS_OK, detail), state


def _check_scheduler(backend: SchedulerBackend) -> DoctorCheck:
    """Check whether the OS scheduler job is registered and loaded."""
    state_text = backend.describe_state()
    lowered = state_text.casefold()
    if "unknown" in lowered:
        return DoctorCheck(
            "scheduler",
            "Scheduler",
            STATUS_FAIL,
            f"{backend.label}: {state_text}",
            "Verify the OS scheduler is accessible, then use Apply Schedule.",
            ACTION_APPLY_SCHEDULE,
        )
    if any(
        token in lowered
        for token in ("not installed", "not loaded", "not registered", "missing")
    ):
        return DoctorCheck(
            "scheduler",
            "Scheduler",
            STATUS_WARN,
            f"{backend.label}: {state_text}",
            "Use Apply Schedule to install and load the scheduled job.",
            ACTION_APPLY_SCHEDULE,
        )
    if "disabled" in lowered:
        return DoctorCheck(
            "scheduler",
            "Scheduler",
            STATUS_WARN,
            f"{backend.label}: {state_text}",
            "Turn on Primer agent to load the scheduled job.",
            ACTION_ENABLE_AGENT,
        )
    return DoctorCheck(
        "scheduler", "Scheduler", STATUS_OK, f"{backend.label}: {state_text}"
    )


def _check_target_binary(
    target_id: str,
    binary_path: str | None,
    *,
    display: str,
    platform: str,
    posix: bool,
) -> DoctorCheck:
    """Check the recorded CLI executable of one target, whose name is *display*."""
    check_id = f"cli_{target_id}"
    label = f"{display} CLI"
    exe = TARGET_EXECUTABLES[target_id]
    if binary_path is None:
        return DoctorCheck(
            check_id,
            label,
            STATUS_FAIL,
            "no binary_path recorded",
            f"Install {exe}, then open Primer Settings to auto-detect or choose it.",
            ACTION_OPEN_SETTINGS_EDITOR,
        )
    try:
        info = Path(binary_path).stat()
    except OSError as exc:
        return DoctorCheck(
            check_id,
            label,
            STATUS_FAIL,
            f"binary missing or unreadable: {exc}",
            f"Install {exe}, then open Primer Settings to auto-detect or choose it.",
            ACTION_OPEN_SETTINGS_EDITOR,
        )
    if not stat.S_ISREG(info.st_mode):
        return DoctorCheck(
            check_id,
            label,
            STATUS_FAIL,
            f"{binary_path} is not a regular file",
            f"Open Primer Settings and point {display} to a valid {exe} executable.",
            ACTION_OPEN_SETTINGS_EDITOR,
        )
    problem = store_alias_problem(
        binary_path, info.st_size, executable=exe
    ) or batch_shim_problem(binary_path, platform, executable=exe)
    if problem is not None:
        return DoctorCheck(
            check_id,
            label,
            STATUS_FAIL,
            problem,
            f"Open Primer Settings and choose the real {exe} executable.",
            ACTION_OPEN_SETTINGS_EDITOR,
        )
    if posix and not os.access(binary_path, os.X_OK):
        return DoctorCheck(
            check_id,
            label,
            STATUS_FAIL,
            f"{binary_path} is not executable",
            f"Grant execute permission on {binary_path}, or choose a valid {exe} in Primer Settings.",
            ACTION_OPEN_SETTINGS_EDITOR,
        )
    return DoctorCheck(check_id, label, STATUS_OK, binary_path)


def _check_target_health(
    target_id: str,
    display: str,
    state: PrimerState,
    now: datetime,
) -> DoctorCheck | None:
    """Return a Doctor check when an enabled target is signed out, failing, or overdue."""
    tstate = state.targets[target_id]
    check_id = f"target_{target_id}"
    if tstate.last_outcome == OUTCOME_SIGNED_OUT:
        return DoctorCheck(
            check_id,
            display,
            STATUS_WARN,
            "paused (signed out)",
            f"Sign in to {display}, then use Ping Now to confirm.",
            ACTION_PING_NOW,
        )
    if is_streak(tstate):
        return DoctorCheck(
            check_id,
            display,
            STATUS_FAIL,
            f"failing ({tstate.consecutive_failures} pings in a row)",
            "Check the log and sign-in state, then use Ping Now to retry.",
            ACTION_PING_NOW,
        )
    if is_slow_overdue(tstate, now):
        return DoctorCheck(
            check_id,
            display,
            STATUS_WARN,
            "slow to answer (overdue)",
            "Check network and CLI responsiveness, then use Ping Now to retry.",
            ACTION_PING_NOW,
        )
    return None


def collect_doctor_report(
    state_dir: Path,
    backend: SchedulerBackend,
    *,
    platform: str,
    posix: bool,
    euid: Callable[[], int],
    version_info: tuple[int, int] | None = None,
    now: datetime | None = None,
    awake_since: datetime | None = None,
) -> DoctorReport:
    """Run all preflight checks and return a structured `DoctorReport`."""
    moment = now if now is not None else datetime.now(UTC)
    checks: list[DoctorCheck] = [
        _check_python(
            version_info
            if version_info is not None
            else (sys.version_info.major, sys.version_info.minor)
        ),
        _check_state_dir(state_dir, posix=posix, euid=euid),
    ]
    config_check, config = _check_config(state_dir)
    checks.append(config_check)
    state_check, state = _check_state(state_dir)
    checks.append(state_check)
    checks.append(_check_scheduler(backend))
    if config is not None:
        shown_state = count_after_gap(state, awake_since, config.poll_minutes)
        names = display_names(shown_state)
        used_ids = [
            tid
            for tid in TARGET_IDS
            if config.targets[tid].enabled or config.targets[tid].show_usage
        ]
        if not used_ids:
            checks.append(
                DoctorCheck(
                    "targets",
                    "Targets",
                    STATUS_WARN,
                    "no target sends pings or shows usage",
                    "Open Primer Settings and turn on pings or usage for a target.",
                    ACTION_OPEN_SETTINGS_EDITOR,
                )
            )
        else:
            for tid in used_ids:
                checks.append(
                    _check_target_binary(
                        tid,
                        config.targets[tid].binary_path,
                        display=names[tid],
                        platform=platform,
                        posix=posix,
                    )
                )
                if config.targets[tid].enabled:
                    health = _check_target_health(tid, names[tid], shown_state, moment)
                    if health is not None:
                        checks.append(health)
    statuses = {check.status for check in checks}
    if STATUS_FAIL in statuses:
        overall = STATUS_FAIL
    elif STATUS_WARN in statuses:
        overall = STATUS_WARN
    else:
        overall = STATUS_OK
    return DoctorReport(
        checks=tuple(checks),
        overall=overall,
        healthy=(overall == STATUS_OK),
    )


def format_doctor_table(report: DoctorReport) -> str:
    """Format *report* as aligned human-readable lines."""
    lines = [f"Doctor summary: {report.overall.upper()}"]
    for check in report.checks:
        tag = check.status.upper().ljust(4)
        lines.append(f"  [{tag}] {check.id}: {check.detail}")
        if check.fix is not None:
            lines.append(f"         fix: {check.fix}")
    return "\n".join(lines) + "\n"


def format_doctor_json(report: DoctorReport) -> str:
    """Format *report* as indented JSON."""
    return json.dumps(report.to_dict(), indent=2) + "\n"
