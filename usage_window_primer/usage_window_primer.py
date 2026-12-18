"""Keep Claude and Antigravity subscription usage windows running while unattended.

CLI entry point: install, set-target, tick, status, render-status, uninstall.
See usage_window_primer.md for the full contract.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime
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

import help_formatter
import stdio_utf8

# The private modules in src/: reachable only
# through this primary script, so the insert targets this file's own directory.
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from failure_alert import is_failing
from headless_streams import missing_streams_opened
from ping_output import OUTCOME_SIGNED_OUT
from process_run import Runner, run_process
from scheduler import AgentError, InstallRequest, SchedulerBackend
from scheduler import InstallRefused, LauncherProgram, live_launcher
from scheduler import default_state_dir, live_tray_layout, select_backend
from state_dir_guard import DefaultStateDir, effective_uid, ensure_private_dir
from state_dir_guard import resolve_state_dir, state_dir_problem, state_dir_text_problem
from state_store import (
    CONFIG_FILENAME,
    DEFAULT_PROMPT,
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
from status_view import LOG_DETAIL_MAX_CHARS as LOG_DETAIL_MAX_CHARS
from status_view import format_status
from target_config_ops import (
    apply_set_target,
    build_installed_config,
    read_ping_output_file,
    refuse_invalid_targets,
    validate_install_settings,
)
from tick_runner import TickContext, run_targets_tick
from window_rules import OUTCOME_WEEKLY_GUARDED, record_manual_last_run

DEFAULT_POLL_MINUTES = 5
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
MODES = ("install", "uninstall", "tick", "status", "render-status", "set-target")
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
        # Shared formatter: hides "(default: None)" on required and unset options (3.12 floor).
        formatter_class=help_formatter.UnsetHidingFormatter,
        epilog=(
            "Prerequisites: macOS (a launchd user agent) or Windows (a Task "
            "Scheduler task), and each enabled target's CLI (claude or agy) on PATH "
            "and signed in when --mode install or --mode set-target runs.\n\n"
            "Run order: --mode install once, and again to change schedule settings; "
            "--mode set-target to toggle targets without reloading the scheduler; "
            "the scheduler runs --mode tick by itself; --mode status any time; "
            "--mode uninstall to stop.\n\n"
            "Exit codes: 0 success; 1 a ping failed, the scheduler did not confirm "
            "the job, or --mode status found a failure streak or signed-out target; "
            "2 bad arguments, no install, an unreadable config or state file, or "
            "a Toolkit Launcher present but not healthy."
        ),
    )
    parser.add_argument("--mode", required=True, choices=MODES, help="What to do.")
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=DefaultStateDir(default_dir),
        help="Directory holding config.json, state.json, and the log.",
    )
    parser.add_argument(
        "--enable",
        action="append",
        choices=TARGET_IDS,
        default=None,
        help="install only: target to enable; repeatable, claude when omitted.",
    )
    parser.add_argument(
        "--target",
        action="append",
        choices=TARGET_IDS,
        default=None,
        help="tick / set-target: target ID (repeatable for tick; once for set-target).",
    )
    parser.add_argument(
        "--state",
        choices=("on", "off"),
        default=None,
        help="set-target only: enable (on) or disable (off) --target.",
    )
    parser.add_argument(
        "--start",
        default=None,
        help="install only: no ping before this ISO 8601 moment (local if naive).",
    )
    parser.add_argument(
        "--last-run",
        default=None,
        help="install only: ISO 8601 moment a ping already happened; window end "
        "becomes it plus 5 hours until a real ping reports the true end.",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="install / set-target: model override; omitted uses each target's built-in model.",
    )
    parser.add_argument(
        "--prompt",
        default=DEFAULT_PROMPT,
        help="install only: the text the ping sends.",
    )
    parser.add_argument(
        "--weekly-floor",
        type=float,
        default=None,
        help="install / set-target: skip priming when weekly quota remaining is at or "
        "below this fraction in [0.0, 1.0).",
    )
    parser.add_argument(
        "--poll-minutes",
        type=int,
        default=DEFAULT_POLL_MINUTES,
        help="install only: minutes between ticks; must divide 60.",
    )
    parser.add_argument(
        "--ping-output-file",
        type=Path,
        default=None,
        help="tick only: classify this recorded ping output instead of running claude "
        "(hand verification; see samples/); needs an explicit --state-dir.",
    )
    return parser


def _load_installed(
    state_dir: Path, err: TextIO
) -> tuple[PrimerConfig, PrimerState] | None:
    """The recorded config and state, or None after reporting why they are unusable."""
    try:
        config = load_config(state_dir)
        state = load_state(state_dir)
    except StoreError as exc:
        print(f"ERROR: {exc}", file=err)
        return None
    if config is None:
        print(
            f"ERROR: no {CONFIG_FILENAME} in {state_dir}; run --mode install first",
            file=err,
        )
        return None
    return config, state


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
    loaded = _load_installed(state_dir, seams.err)
    if loaded is None:
        return EXIT_USAGE
    config, state = loaded
    selected = (
        tuple(tid for tid in TARGET_IDS if tid in args.target)
        if args.target
        else TARGET_IDS
    )
    if refuse_invalid_targets(config, selected, platform=seams.platform, err=seams.err):
        return EXIT_USAGE
    recorded: str | None = None
    if args.ping_output_file is not None:
        recorded = read_ping_output_file(args.ping_output_file, seams.err)
        if recorded is None:
            return EXIT_USAGE
    ctx = TickContext(
        state_dir,
        seams.now(),
        seams.run,
        seams.environ,
        seams.platform,
        seams.err,
        recorded,
    )
    return EXIT_FAILED if run_targets_tick(config, state, selected, ctx) else EXIT_OK


def run_status(args: argparse.Namespace, seams: BoundSeams) -> int:
    """Print what is configured and recorded, and whether the scheduler has the job."""
    if _refuse_unsafe_state_dir(args.state_dir, seams):
        return EXIT_USAGE
    loaded = _load_installed(args.state_dir, seams.err)
    if loaded is None:
        return EXIT_USAGE
    config, state = loaded
    backend = _backend(seams)
    job = (backend.label, backend.describe_state())
    text = format_status(
        config, state, now=seams.now(), state_dir=args.state_dir, job=job
    )
    print(text, end="", file=seams.out)
    unhealthy = any(
        config.targets[tid].enabled
        and (
            state.targets[tid].last_outcome == OUTCOME_SIGNED_OUT
            or (
                state.targets[tid].last_outcome != OUTCOME_WEEKLY_GUARDED
                and is_failing(state.targets[tid].consecutive_failures)
            )
        )
        for tid in TARGET_IDS
    )
    return EXIT_FAILED if unhealthy else EXIT_OK


def run_render_status(args: argparse.Namespace, seams: BoundSeams) -> int:
    """Regenerate ``status.html`` in the state directory without pinging."""
    state_dir: Path = args.state_dir
    if _refuse_unsafe_state_dir(state_dir, seams):
        return EXIT_USAGE
    try:
        config = load_config(state_dir)
        state = load_state(state_dir)
    except StoreError as exc:
        print(f"ERROR: {exc}", file=seams.err)
        return EXIT_USAGE
    written = write_status_html(state_dir, config, state, now=seams.now())
    print(written, file=seams.out)
    return EXIT_OK


def run_set_target(args: argparse.Namespace, seams: BoundSeams) -> int:
    """Toggle one target on/off in ``config.json`` and re-render ``status.html``."""
    if not args.target or len(args.target) != 1:
        print("ERROR: --mode set-target requires exactly one --target", file=seams.err)
        return EXIT_USAGE
    if args.state is None:
        print("ERROR: --mode set-target requires --state on|off", file=seams.err)
        return EXIT_USAGE
    state_dir: Path = args.state_dir
    if _refuse_unsafe_state_dir(state_dir, seams):
        return EXIT_USAGE
    loaded = _load_installed(state_dir, seams.err)
    if loaded is None:
        return EXIT_USAGE
    config, state = loaded
    tid = args.target[0]
    new_config = apply_set_target(
        config,
        target_id=tid,
        turning_on=(args.state == "on"),
        model=args.model,
        weekly_floor=args.weekly_floor,
        which=seams.which,
        platform=seams.platform,
        err=seams.err,
    )
    if new_config is None:
        return EXIT_USAGE
    save_config(state_dir, new_config)
    write_status_html(state_dir, new_config, state, now=seams.now())
    print(f"Updated target {tid}: state={args.state}", file=seams.out)
    return EXIT_OK


def run_install(args: argparse.Namespace, seams: BoundSeams) -> int:
    """Validate the settings, record them, then schedule the job and confirm it."""
    validated = validate_install_settings(
        poll_minutes=args.poll_minutes,
        start_text=args.start,
        last_run_text=args.last_run,
        prompt=args.prompt,
        model=args.model,
        weekly_floor=args.weekly_floor,
        enable=args.enable,
        now=seams.now(),
        which=seams.which,
        platform=seams.platform,
        err=seams.err,
    )
    if validated is None:
        return EXIT_USAGE
    start, last_run, enabled, floor, binaries = validated
    state_dir: Path = args.state_dir
    if _refuse_unsafe_state_dir(state_dir, seams):
        return EXIT_USAGE
    try:
        state = load_state(state_dir)
    except StoreError as exc:
        print(f"ERROR: {exc}", file=seams.err)
        return EXIT_USAGE
    created = ensure_private_dir(state_dir)
    if created is not None:
        print(f"ERROR: {created}", file=seams.err)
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
    # Recorded before the job is scheduled: launchd's RunAtLoad fires a tick at
    # bootstrap, and that tick reads config.json and state.json.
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
    backend = _backend(seams, for_install=True)
    try:
        backend.install(
            InstallRequest(seams.python, seams.script, state_dir, args.poll_minutes)
        )
    except AgentError as exc:
        print(f"ERROR: {exc}", file=seams.err)
        return EXIT_USAGE if isinstance(exc, InstallRefused) else EXIT_FAILED
    write_status_html(state_dir, config, effective_state, now=seams.now())
    print(
        f"Installed the {backend.label}: a tick every {args.poll_minutes} min, at wake, "
        f"and at login; state in {state_dir}",
        file=seams.out,
    )
    return EXIT_OK


def run_uninstall(args: argparse.Namespace, seams: BoundSeams) -> int:
    """Remove the scheduled job and confirm it is gone; the state directory is kept."""
    backend = _backend(seams)
    try:
        backend.uninstall()
    except AgentError as exc:
        print(f"ERROR: {exc}", file=seams.err)
        return EXIT_FAILED
    print(
        f"Uninstalled the {backend.label}; state kept in {args.state_dir}",
        file=seams.out,
    )
    return EXIT_OK


_HANDLERS: dict[str, Callable[[argparse.Namespace, BoundSeams], int]] = {
    "install": run_install,
    "uninstall": run_uninstall,
    "tick": run_tick,
    "status": run_status,
    "render-status": run_render_status,
    "set-target": run_set_target,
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
    chosen: Path = args.state_dir if args.state_dir_given else args.state_dir.path
    problem = state_dir_text_problem(str(chosen))
    if problem is not None:
        parser.error(problem)
    args.state_dir = resolve_state_dir(chosen)
    with missing_streams_opened(seams.out, seams.err, args.state_dir) as (out, err):
        return _HANDLERS[args.mode](args, bind_streams(seams, out, err))


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
