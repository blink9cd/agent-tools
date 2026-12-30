"""Constants and mode helpers supporting ``usage_window_primer.py``.

Keeps ``usage_window_primer.py`` under the file-length cap while leaving
``build_parser`` in the entry-point script alongside ``usage_window_primer.md``.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Final, TextIO

from check_gap import count_after_gap
from config_editor import apply_set_config
from doctor import collect_doctor_report, format_doctor_json, format_doctor_table
from ping_output import OUTCOME_SIGNED_OUT
from scheduler import AgentError, InstallRefused, InstallRequest, SchedulerBackend
from slow_rule import is_streak
from state_dir_guard import ensure_private_dir
from state_store import (
    CONFIG_FILENAME,
    TARGET_IDS,
    PrimerConfig,
    PrimerState,
    StoreError,
    load_config,
    load_state,
    save_config,
    save_state,
)
from status_html import write_status_html
from status_view import format_status
from target_config_ops import (
    apply_set_target,
    build_installed_config,
    validate_install_settings,
)
from tick_lock import run_exclusively
from window_rules import record_manual_last_run

DEFAULT_POLL_MINUTES = 5
MODES = (
    "install",
    "uninstall",
    "tick",
    "status",
    "render-status",
    "set-target",
    "doctor",
    "set-config",
    "apply-schedule",
    "set-state-aside",
    "reset-config",
)
DOCTOR_FORMATS = ("table", "json")
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
#: Another tick holds `tick.lock`, so this command did nothing. The menu-bar tray's
#: Ping Now names the same number (`Commands.skippedExitCode`).
EXIT_SKIPPED: Final = 3


class DefaultInt(int):
    """Integer default sentinel distinguishing an omitted option from an explicit value."""


class DefaultStr(str):
    """String default sentinel distinguishing an omitted option from an explicit value."""


def infer_agent_enabled(backend_state: str) -> bool | None:
    """Infer whether the scheduler job is enabled from `backend.describe_state()`.

    Returns None when the state is unknown so the page never falsely reports Off.
    """
    lowered = backend_state.casefold()
    if "unknown" in lowered:
        return None
    inactive = (
        "not installed",
        "not loaded",
        "not registered",
        "missing",
        "disabled",
    )
    return not any(token in lowered for token in inactive)


def validate_mode_flags(args: argparse.Namespace, err: TextIO) -> bool:
    """Reject mode-specific flags paired with the wrong mode; True when valid."""
    checks = (
        (
            args.mode != "doctor" and args.format_given,
            "--format is for --mode doctor only",
        ),
        (
            args.mode != "set-config" and args.config_json is not None,
            "--config-json is for --mode set-config only",
        ),
        (
            args.mode != "render-status" and args.agent_enabled is not None,
            "--agent-enabled is for --mode render-status only",
        ),
        (
            args.mode != "tick" and args.retry_usage,
            "--retry-usage is for --mode tick only",
        ),
    )
    for invalid, message in checks:
        if invalid:
            print(f"ERROR: {message}", file=err)
            return False
    return True


def execute_render_status(
    state_dir: Path,
    *,
    now: datetime,
    awake_since: datetime | None,
    out: TextIO,
    err: TextIO,
    agent_enabled: bool | None = None,
    resolve_agent_enabled: Callable[[], bool | None] | None = None,
) -> int:
    """Regenerate ``status.html`` in *state_dir* without pinging."""
    try:
        config = load_config(state_dir)
        state = load_state(state_dir)
    except StoreError as exc:
        print(f"ERROR: {exc}", file=err)
        return EXIT_USAGE
    if config is not None:
        state = count_after_gap(state, awake_since, config.poll_minutes)
    resolved_enabled = (
        agent_enabled
        if agent_enabled is not None or resolve_agent_enabled is None
        else resolve_agent_enabled()
    )
    try:
        written = write_status_html(
            state_dir, config, state, now=now, agent_enabled=resolved_enabled
        )
    except OSError as exc:
        print(f"ERROR: {exc}", file=err)
        return EXIT_FAILED
    print(written, file=out)
    return EXIT_OK


def _switch(text: str | None) -> bool | None:
    """An ``on`` or ``off`` option as a boolean, or None when it was not given."""
    return None if text is None else text == "on"


def _write_status_page(
    state_dir: Path,
    config: PrimerConfig,
    state: PrimerState,
    *,
    now: datetime,
    agent_enabled: bool | None,
    err: TextIO,
) -> bool:
    """Write ``status.html`` and return True, or report the OSError and return False."""
    try:
        write_status_html(
            state_dir, config, state, now=now, agent_enabled=agent_enabled
        )
    except OSError as exc:
        print(f"ERROR: could not write status page: {exc}", file=err)
        return False
    return True


def execute_set_target(
    args: argparse.Namespace,
    load_shown: Callable[[], tuple[PrimerConfig, PrimerState] | None],
    *,
    now: Callable[[], datetime],
    which: Callable[[str], str | None],
    platform: str,
    out: TextIO,
    err: TextIO,
) -> int:
    """Apply ``--mode set-target`` under the tick lock, save atomically, and render status."""

    def _apply() -> int:
        loaded = load_shown()
        if loaded is None:
            return EXIT_USAGE
        config, state = loaded
        tid = args.target[0]
        new_config = apply_set_target(
            config,
            target_id=tid,
            pings=_switch(args.state),
            show_usage=_switch(args.show_usage),
            model=args.model,
            weekly_floor=args.weekly_floor,
            which=which,
            platform=platform,
            err=err,
        )
        if new_config is None:
            return EXIT_USAGE
        save_config(args.state_dir, new_config)
        if not _write_status_page(
            args.state_dir, new_config, state, now=now(), agent_enabled=None, err=err
        ):
            return EXIT_FAILED
        given = (("state", args.state), ("show_usage", args.show_usage))
        changes = " ".join(
            f"{name}={value}" for name, value in given if value is not None
        )
        print(f"Updated target {tid}: {changes}", file=out)
        return EXIT_OK

    return run_exclusively(
        args.state_dir,
        _apply,
        lambda: EXIT_SKIPPED,
        out=out,
        err=err,
    )


def execute_doctor(
    state_dir: Path,
    backend: SchedulerBackend,
    *,
    fmt: str,
    platform: str,
    posix: bool,
    euid: Callable[[], int],
    out: TextIO,
    now: datetime | None = None,
    awake_since: datetime | None = None,
) -> int:
    """Run preflight doctor checks and print table or JSON output."""
    report = collect_doctor_report(
        state_dir,
        backend,
        platform=platform,
        posix=posix,
        euid=euid,
        now=now,
        awake_since=awake_since,
    )
    text = format_doctor_json(report) if fmt == "json" else format_doctor_table(report)
    print(text, end="", file=out)
    return EXIT_OK if report.healthy else EXIT_FAILED


def execute_set_config(
    args: argparse.Namespace,
    load_shown: Callable[[], tuple[PrimerConfig, PrimerState] | None],
    *,
    now: Callable[[], datetime],
    which: Callable[[str], str | None],
    platform: str,
    out: TextIO,
    err: TextIO,
) -> int:
    """Apply ``--mode set-config`` under the tick lock, save atomically, and render status."""

    def _apply() -> int:
        loaded = load_shown()
        if loaded is None:
            return EXIT_USAGE
        config, state = loaded
        poll_minutes = int(args.poll_minutes) if args.poll_minutes_given else None
        prompt = str(args.prompt) if args.prompt_given else None
        new_config = apply_set_config(
            config,
            config_json=args.config_json,
            poll_minutes=poll_minutes,
            start_text=args.start,
            prompt=prompt,
            targets=args.target,
            state_text=args.state,
            show_usage_text=args.show_usage,
            model=args.model,
            weekly_floor=args.weekly_floor,
            which=which,
            platform=platform,
            err=err,
        )
        if new_config is None:
            return EXIT_USAGE
        save_config(args.state_dir, new_config)
        if not _write_status_page(
            args.state_dir, new_config, state, now=now(), agent_enabled=None, err=err
        ):
            return EXIT_FAILED
        print(f"Updated {CONFIG_FILENAME} in {args.state_dir}", file=out)
        return EXIT_OK

    return run_exclusively(
        args.state_dir,
        _apply,
        lambda: EXIT_SKIPPED,
        out=out,
        err=err,
    )


def execute_status(
    state_dir: Path,
    config: PrimerConfig,
    state: PrimerState,
    backend: SchedulerBackend,
    *,
    now: datetime,
    out: TextIO,
) -> int:
    """Print the status report; return 1 when any enabled target's pings are unhealthy.

    A usage read never changes the exit code, whatever it found.
    """
    job = (backend.label, backend.describe_state())
    text = format_status(config, state, now=now, state_dir=state_dir, job=job)
    print(text, end="", file=out)
    unhealthy = any(
        config.targets[tid].enabled
        and (
            state.targets[tid].last_outcome == OUTCOME_SIGNED_OUT
            or is_streak(state.targets[tid])
        )
        for tid in TARGET_IDS
    )
    return EXIT_FAILED if unhealthy else EXIT_OK


def execute_apply_schedule(
    state_dir: Path,
    load_shown: Callable[[], tuple[PrimerConfig, PrimerState] | None],
    *,
    now: Callable[[], datetime],
    python: str,
    script: str,
    make_backend: Callable[[], SchedulerBackend],
    out: TextIO,
    err: TextIO,
) -> int:
    """Re-apply the OS scheduler using `config.json`'s `poll_minutes` without resetting targets."""

    def _apply() -> int:
        loaded = load_shown()
        if loaded is None:
            return EXIT_USAGE
        config, state = loaded
        backend = make_backend()
        request = InstallRequest(python, script, state_dir, config.poll_minutes)
        try:
            backend.install(request)
        except AgentError as exc:
            print(f"ERROR: {exc}", file=err)
            return EXIT_USAGE if isinstance(exc, InstallRefused) else EXIT_FAILED
        if not _write_status_page(
            state_dir, config, state, now=now(), agent_enabled=True, err=err
        ):
            return EXIT_FAILED
        print(
            f"Applied schedule to the {backend.label}: a tick every "
            f"{config.poll_minutes} min, at wake, and at login; state in {state_dir}",
            file=out,
        )
        return EXIT_OK

    return run_exclusively(
        state_dir,
        _apply,
        lambda: EXIT_SKIPPED,
        out=out,
        err=err,
    )


def execute_install(
    args: argparse.Namespace,
    *,
    now: datetime,
    which: Callable[[str], str | None],
    platform: str,
    request: InstallRequest,
    make_backend: Callable[[], SchedulerBackend],
    refuse_unsafe: Callable[[Path], bool],
    out: TextIO,
    err: TextIO,
) -> int:
    """Validate settings, persist config/state, register scheduler job, and render HTML."""
    validated = validate_install_settings(
        poll_minutes=args.poll_minutes,
        start_text=args.start,
        last_run_text=args.last_run,
        prompt=args.prompt,
        model=args.model,
        weekly_floor=args.weekly_floor,
        enable=args.enable,
        now=now,
        which=which,
        platform=platform,
        err=err,
    )
    if validated is None:
        return EXIT_USAGE
    start, last_run, enabled, floor, binaries = validated
    state_dir: Path = args.state_dir
    if refuse_unsafe(state_dir):
        return EXIT_USAGE
    created = ensure_private_dir(state_dir)
    if created is not None:
        print(f"ERROR: {created}", file=err)
        return EXIT_USAGE

    def _install() -> int:
        try:
            state = load_state(state_dir)
        except StoreError as exc:
            print(f"ERROR: {exc}", file=err)
            return EXIT_USAGE
        config = build_installed_config(
            poll_minutes=args.poll_minutes,
            start=start,
            enabled=enabled,
            binaries=binaries,
            model=args.model,
            prompt=args.prompt,
            weekly_floor=floor,
        )
        save_config(state_dir, config)
        effective_state = state
        if last_run is not None:
            effective_state = PrimerState(
                targets={
                    tid: record_manual_last_run(tstate, last_run)
                    if tid in enabled
                    else tstate
                    for tid, tstate in state.targets.items()
                }
            )
            save_state(state_dir, effective_state)
        backend = make_backend()
        try:
            backend.install(request)
        except AgentError as exc:
            print(f"ERROR: {exc}", file=err)
            return EXIT_USAGE if isinstance(exc, InstallRefused) else EXIT_FAILED
        if not _write_status_page(
            state_dir, config, effective_state, now=now, agent_enabled=True, err=err
        ):
            return EXIT_FAILED
        print(
            f"Installed the {backend.label}: a tick every {args.poll_minutes} min, at wake, "
            f"and at login; state in {state_dir}",
            file=out,
        )
        return EXIT_OK

    return run_exclusively(
        state_dir,
        _install,
        lambda: EXIT_SKIPPED,
        out=out,
        err=err,
    )


def execute_uninstall(
    state_dir: Path, backend: SchedulerBackend, *, out: TextIO, err: TextIO
) -> int:
    """Remove the scheduled job and confirm it is gone; the state directory is kept."""
    try:
        backend.uninstall()
    except AgentError as exc:
        print(f"ERROR: {exc}", file=err)
        return EXIT_FAILED
    print(
        f"Uninstalled the {backend.label}; state kept in {state_dir}",
        file=out,
    )
    return EXIT_OK
