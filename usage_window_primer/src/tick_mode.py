"""``--mode tick``: one tick from the recorded files, or what a skipped one answers.

`tick_lock` decides which of the two runs. Kept out of ``usage_window_primer.py`` for the
file-length cap, as `cli_modes` is.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TextIO

from cli_modes import (
    EXIT_FAILED,
    EXIT_OK,
    EXIT_USAGE,
)
from cli_modes import (
    EXIT_SKIPPED as EXIT_SKIPPED,
)
from state_store import (
    CONFIG_FILENAME,
    TARGET_IDS,
    PrimerConfig,
    PrimerState,
    StoreError,
    load_config,
    load_state,
)
from target_config_ops import read_ping_output_file, refuse_invalid_targets
from tick_runner import TickContext, is_recorded_tick_failed, run_targets_tick


def load_installed(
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
            f"ERROR: no {CONFIG_FILENAME} in {state_dir}; open Primer Settings to "
            "choose Reset Settings or Install",
            file=err,
        )
        return None
    return config, state


def _selected_targets(asked: Sequence[str] | None) -> tuple[str, ...]:
    """The targets ``--target`` *asked* for, in canonical order; every one by default."""
    return tuple(tid for tid in TARGET_IDS if not asked or tid in asked)


def execute_tick(args: argparse.Namespace, context: Callable[[], TickContext]) -> int:
    """Prime every selected enabled target whose window has ended; return the exit code."""
    ctx = context()
    loaded = load_installed(ctx.state_dir, ctx.err)
    if loaded is None:
        return EXIT_USAGE
    config, state = loaded
    selected = _selected_targets(args.target)
    if refuse_invalid_targets(config, selected, platform=ctx.platform, err=ctx.err):
        return EXIT_USAGE
    if args.ping_output_file is not None:
        recorded = read_ping_output_file(args.ping_output_file, ctx.err)
        if recorded is None:
            return EXIT_USAGE
        ctx = replace(ctx, recorded_claude_output=recorded)
    return EXIT_FAILED if run_targets_tick(config, state, selected, ctx) else EXIT_OK


def execute_skip(args: argparse.Namespace, context: Callable[[], TickContext]) -> int:
    """The exit code of a tick that did nothing because another one is running.

    `EXIT_SKIPPED` when ``--report-skip`` asks for it. Else the verdict the recorded state
    implies: a scheduler shows only the last exit code, so a skip that answered 0 would
    hide a failure the tick before it had reported.
    """
    if args.report_skip:
        return EXIT_SKIPPED
    ctx = context()
    loaded = load_installed(ctx.state_dir, ctx.err)
    if loaded is None:
        return EXIT_USAGE
    config, state = loaded
    failed = is_recorded_tick_failed(config, state, _selected_targets(args.target), ctx)
    return EXIT_FAILED if failed else EXIT_OK
