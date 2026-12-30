"""Keep Claude and Antigravity subscription usage windows running while unattended.

CLI entry point: install, uninstall, apply-schedule, tick, status, render-status,
set-target, doctor, set-config, set-state-aside, reset-config. See usage_window_primer.md.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TextIO

# stdio_utf8 and help_formatter, at one fixed place each: their folders directly under the
# repository root, this file's grandparent (stdio_utf8/stdio_utf8.md, "How this project's
# tools import it"). Appended, not inserted, so neither can shadow src/ or the standard
# library. Not a search of the parent directories: with a folder missing, a search would
# reach past the clone and import whatever same-named folder it found above it; a fixed
# path fails at the import instead.
sys.path += [
    str(Path(__file__).resolve().parents[1] / name)
    for name in ("stdio_utf8", "help_formatter")
]

import help_formatter as help_formatter
import stdio_utf8

# The private modules in src/: reachable only
# through this primary script, so the insert targets this file's own directory.
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from awake_since import awake_since
from check_gap import count_after_gap
from cli_modes import (
    DEFAULT_POLL_MINUTES as DEFAULT_POLL_MINUTES,
)
from cli_modes import (
    DefaultInt,
    DefaultStr,
    execute_apply_schedule,
    execute_doctor,
    execute_install,
    execute_render_status,
    execute_set_config,
    execute_set_target,
    execute_status,
    execute_uninstall,
    infer_agent_enabled,
    validate_mode_flags,
)
from cli_modes import (
    MODES as MODES,
)
from cli_parser import add_cli_arguments
from headless_streams import missing_streams_opened
from process_run import Runner, run_process
from scheduler import InstallRequest, SchedulerBackend
from scheduler import LauncherProgram, live_launcher
from scheduler import default_state_dir, live_tray_layout, select_backend
from state_aside import reset_config, set_state_aside
from state_dir_guard import DefaultStateDir, effective_uid
from state_dir_guard import resolve_state_dir, state_dir_problem, state_dir_text_problem
from state_store import PrimerConfig, PrimerState
from status_view import LOG_DETAIL_MAX_CHARS as LOG_DETAIL_MAX_CHARS
from tick_lock import run_exclusively
from tick_mode import EXIT_SKIPPED as EXIT_SKIPPED
from tick_mode import execute_skip, execute_tick, load_installed
from tick_runner import TickContext

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
# Whether the host running this process is a POSIX one. The state-dir guard reads the
# real filesystem, so it follows this, never the platform seam, which tests fake.
POSIX_HOST = os.name == "posix"


def _utc_now() -> datetime:
    """The current moment, in UTC."""
    return datetime.now(UTC)


def _which(name: str) -> str | None:
    """The absolute path *name* resolves to on PATH, or None."""
    return shutil.which(name)


@dataclass(frozen=True)
class Seams:
    """Everything a mode touches outside this process, injectable as one unit for tests."""

    run: Runner = run_process
    now: Callable[[], datetime] = _utc_now
    which: Callable[[str], str | None] = _which
    home: Path = field(default_factory=Path.home)
    environ: Mapping[str, str] = field(default_factory=lambda: os.environ)
    python: str = sys.executable
    script: str = str(Path(__file__).resolve())
    # None under pythonw.exe, which has no console; main swaps in log files then.
    out: TextIO | None = field(default_factory=lambda: sys.stdout)
    err: TextIO | None = field(default_factory=lambda: sys.stderr)
    platform: str = sys.platform
    euid: Callable[[], int] = effective_uid
    # The tray's layout.json, naming the app Login Items files the agent under.
    tray_layout: Callable[[], Path | None] = live_tray_layout
    # The Toolkit Launcher seam choosing the agent's program; None keeps the direct form.
    launcher: Callable[[], LauncherProgram | None] = live_launcher
    # When this machine last woke or started, None where that is not known.
    awake_since: Callable[[], datetime | None] = awake_since


@dataclass(frozen=True)
class BoundSeams(Seams):
    """Seams with concrete streams so handlers cannot print to None."""

    out: TextIO = field(kw_only=True)
    err: TextIO = field(kw_only=True)


def bind_streams(seams: Seams, out: TextIO, err: TextIO) -> BoundSeams:
    """*seams* with *out* and *err* as its streams."""
    kept = {f.name: getattr(seams, f.name) for f in fields(seams)}
    return BoundSeams(**{**kept, "out": out, "err": err})


def build_parser(default_dir: Path) -> argparse.ArgumentParser:
    """The argument parser; *default_dir* is the state directory when none is given."""
    parser = argparse.ArgumentParser(
        description=(
            "Keep Claude and Antigravity subscription usage windows running while this "
            "machine is unattended."
        ),
        formatter_class=help_formatter.UnsetHidingFormatter,
        epilog=(
            "Prerequisites: macOS (a launchd user agent) or Windows (a Task "
            "Scheduler task), and each enabled target's CLI (claude or agy) on PATH "
            "and signed in when --mode install or --mode set-target runs.\n\n"
            "Run order: --mode install once for initial setup; "
            "--mode set-target to toggle targets without reloading the scheduler; "
            "--mode set-config to update config.json atomically; "
            "--mode apply-schedule to change schedule settings and reload the "
            "scheduler without resetting targets; "
            "--mode doctor to run preflight checks; "
            "the scheduler runs --mode tick by itself; --mode status any time; "
            "--mode render-status to regenerate status.html without pinging; "
            "--mode set-state-aside or --mode reset-config to recover an unreadable "
            "state.json or config.json; --mode uninstall to stop.\n\n"
            "Exit codes: 0 success; 1 a ping failed, a tick could not persist state, "
            "log, or status.html, the scheduler did not confirm the job, "
            "--mode render-status, --mode install, --mode apply-schedule, "
            "--mode set-target, or --mode set-config could not write status.html, "
            "--mode set-state-aside or --mode reset-config could not move or write the "
            "file, --mode status found a failure streak or signed-out target, or "
            "--mode doctor reported a warning or failure; "
            "2 bad arguments, no install, an unreadable config or state file, or "
            "a Toolkit Launcher present but not healthy; 3 a tick given "
            "--report-skip, --mode install, --mode set-target, --mode set-config, "
            "--mode apply-schedule, --mode set-state-aside, or --mode reset-config "
            "did nothing because another tick is running."
        ),
    )
    add_cli_arguments(parser, default_dir)
    return parser


def _refuse_unsafe_state_dir(state_dir: Path, seams: BoundSeams) -> bool:
    """Whether *state_dir* is unsafe to run from (`state_dir_guard`), after reporting why."""
    problem = state_dir_problem(state_dir, posix=POSIX_HOST, euid=seams.euid)
    if problem is not None:
        print(f"ERROR: {problem}", file=seams.err)
    return problem is not None


def _backend(seams: Seams, *, for_install: bool = False) -> SchedulerBackend:
    """The scheduler backend this platform uses, wired to the injected seams."""
    install_posix = for_install and seams.platform != "win32"
    return select_backend(
        seams.platform,
        run=seams.run,
        home=seams.home,
        environ=seams.environ,
        tray_layout=seams.tray_layout() if install_posix else None,
        launcher=seams.launcher() if install_posix else None,
    )


def run_tick(args: argparse.Namespace, seams: BoundSeams) -> int:
    """One scheduled tick: prime every selected enabled target whose window has ended."""
    state_dir: Path = args.state_dir
    if args.ping_output_file is not None and not args.state_dir_given:
        print("ERROR: --ping-output-file needs an explicit --state-dir", file=seams.err)
        return EXIT_USAGE
    if _refuse_unsafe_state_dir(state_dir, seams):
        return EXIT_USAGE

    def context() -> TickContext:
        """The tick's inputs, its time taken when it is called: under the lock."""
        return TickContext(
            state_dir,
            seams.now(),
            seams.run,
            seams.environ,
            seams.platform,
            seams.err,
            awake_since=seams.awake_since(),
            force_usage_on_error=args.retry_usage,
        )

    return run_exclusively(
        state_dir,
        partial(execute_tick, args, context),
        partial(execute_skip, args, context),
        out=seams.out,
        err=seams.err,
    )


def _load_shown(
    state_dir: Path, seams: BoundSeams
) -> tuple[PrimerConfig, PrimerState] | None:
    """The recorded config and state to show now, or None after saying why not.

    The state is read as it stands since the machine last woke, before any tick has run.
    """
    loaded = load_installed(state_dir, seams.err)
    if loaded is None:
        return None
    config, state = loaded
    return config, count_after_gap(state, seams.awake_since(), config.poll_minutes)


def run_status(args: argparse.Namespace, seams: BoundSeams) -> int:
    """Print what is configured and recorded, and whether the scheduler has the job."""
    if _refuse_unsafe_state_dir(args.state_dir, seams):
        return EXIT_USAGE
    loaded = _load_shown(args.state_dir, seams)
    if loaded is None:
        return EXIT_USAGE
    config, state = loaded
    return execute_status(
        args.state_dir, config, state, _backend(seams), now=seams.now(), out=seams.out
    )


def run_render_status(args: argparse.Namespace, seams: BoundSeams) -> int:
    """Regenerate ``status.html`` in the state directory without pinging."""
    if _refuse_unsafe_state_dir(args.state_dir, seams):
        return EXIT_USAGE
    override: bool | None = (
        args.agent_enabled == "on" if args.agent_enabled is not None else None
    )
    return execute_render_status(
        args.state_dir,
        now=seams.now(),
        awake_since=seams.awake_since(),
        out=seams.out,
        err=seams.err,
        agent_enabled=override,
        resolve_agent_enabled=lambda: infer_agent_enabled(
            _backend(seams).describe_state()
        ),
    )


def run_set_target(args: argparse.Namespace, seams: BoundSeams) -> int:
    """Turn one target's pings or usage on or off, and re-render ``status.html``."""
    if not args.target or len(args.target) != 1:
        print("ERROR: --mode set-target requires exactly one --target", file=seams.err)
        return EXIT_USAGE
    if args.state is None and args.show_usage is None:
        print(
            "ERROR: --mode set-target requires --state on|off or --show-usage on|off",
            file=seams.err,
        )
        return EXIT_USAGE
    if _refuse_unsafe_state_dir(args.state_dir, seams):
        return EXIT_USAGE
    return execute_set_target(
        args,
        lambda: _load_shown(args.state_dir, seams),
        now=seams.now,
        which=seams.which,
        platform=seams.platform,
        out=seams.out,
        err=seams.err,
    )


def run_install(args: argparse.Namespace, seams: BoundSeams) -> int:
    """Validate the settings, record them, then schedule the job and confirm it."""
    return execute_install(
        args,
        now=seams.now(),
        which=seams.which,
        platform=seams.platform,
        request=InstallRequest(
            seams.python, seams.script, args.state_dir, args.poll_minutes
        ),
        make_backend=lambda: _backend(seams, for_install=True),
        refuse_unsafe=lambda path: _refuse_unsafe_state_dir(path, seams),
        out=seams.out,
        err=seams.err,
    )


def run_uninstall(args: argparse.Namespace, seams: BoundSeams) -> int:
    """Remove the scheduled job and confirm it is gone; the state directory is kept."""
    return execute_uninstall(
        args.state_dir, _backend(seams), out=seams.out, err=seams.err
    )


def run_doctor(args: argparse.Namespace, seams: BoundSeams) -> int:
    """Run preflight checks on runtime, state directory, config, state, scheduler, and CLIs."""
    return execute_doctor(
        args.state_dir,
        _backend(seams),
        fmt=args.format,
        platform=seams.platform,
        posix=POSIX_HOST,
        euid=seams.euid,
        out=seams.out,
        now=seams.now(),
        awake_since=seams.awake_since(),
    )


def run_apply_schedule(args: argparse.Namespace, seams: BoundSeams) -> int:
    """Re-apply the scheduler from `config.json` without resetting per-target settings."""
    if _refuse_unsafe_state_dir(args.state_dir, seams):
        return EXIT_USAGE
    return execute_apply_schedule(
        args.state_dir,
        lambda: _load_shown(args.state_dir, seams),
        now=seams.now,
        python=seams.python,
        script=seams.script,
        make_backend=lambda: _backend(seams, for_install=True),
        out=seams.out,
        err=seams.err,
    )


def run_set_config(args: argparse.Namespace, seams: BoundSeams) -> int:
    """Validate and atomically update ``config.json``, then re-render ``status.html``."""
    if _refuse_unsafe_state_dir(args.state_dir, seams):
        return EXIT_USAGE
    return execute_set_config(
        args,
        lambda: _load_shown(args.state_dir, seams),
        now=seams.now,
        which=seams.which,
        platform=seams.platform,
        out=seams.out,
        err=seams.err,
    )


def run_move_aside(args: argparse.Namespace, seams: BoundSeams) -> int:
    """Move a ``state.json`` or ``config.json`` that cannot be read aside, by the mode."""
    if _refuse_unsafe_state_dir(args.state_dir, seams):
        return EXIT_USAGE
    act = reset_config if args.mode == "reset-config" else set_state_aside
    return act(args.state_dir, seams.now, out=seams.out, err=seams.err)


_HANDLERS: dict[str, Callable[[argparse.Namespace, BoundSeams], int]] = {
    "install": run_install,
    "uninstall": run_uninstall,
    "tick": run_tick,
    "status": run_status,
    "render-status": run_render_status,
    "set-target": run_set_target,
    "doctor": run_doctor,
    "set-config": run_set_config,
    "apply-schedule": run_apply_schedule,
    "set-state-aside": run_move_aside,
    "reset-config": run_move_aside,
}


def main(argv: list[str] | None = None, *, seams: Seams | None = None) -> int:
    """Parse the arguments and run the chosen mode. Returns the exit code."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    if seams is None:
        seams = Seams()
    default_dir = default_state_dir(seams.home, seams.environ, seams.platform)
    parser = build_parser(default_dir)
    args = parser.parse_args(argv)
    args.state_dir_given = not isinstance(args.state_dir, DefaultStateDir)
    args.poll_minutes_given = not isinstance(args.poll_minutes, DefaultInt)
    args.prompt_given = not isinstance(args.prompt, DefaultStr)
    args.format_given = not isinstance(args.format, DefaultStr)
    args.poll_minutes = int(args.poll_minutes)
    args.prompt = str(args.prompt)
    args.format = str(args.format)
    chosen: Path = args.state_dir if args.state_dir_given else args.state_dir.path
    problem = state_dir_text_problem(str(chosen))
    if problem is not None:
        parser.error(problem)
    args.state_dir = resolve_state_dir(chosen)
    if (seams.out is None or seams.err is None) and _refuse_unsafe_state_dir(
        args.state_dir,
        bind_streams(seams, seams.out or sys.stdout, seams.err or sys.stderr),
    ):
        return EXIT_USAGE
    with contextlib.ExitStack() as stack:
        try:
            out, err = stack.enter_context(
                missing_streams_opened(seams.out, seams.err, args.state_dir)
            )
        except OSError as exc:
            if seams.err is not None:
                print(f"ERROR: {exc}", file=seams.err)
            return EXIT_USAGE
        bound = bind_streams(seams, out, err)
        if not validate_mode_flags(args, bound.err):
            return EXIT_USAGE
        return _HANDLERS[args.mode](args, bound)


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
