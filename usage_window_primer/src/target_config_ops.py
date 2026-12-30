"""Validation and config mutation helpers for ``install``, ``set-target``, and ``tick``."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Final, TextIO

from atomic_io import read_bytes_nofollow
from install_checks import (
    batch_shim_problem,
    cli_binary_problem,
    locate_cli,
    validate_last_run,
    validate_model,
    validate_prompt,
    validate_weekly_floor,
)
from scheduler import validate_poll_minutes
from state_store import (
    CONFIG_FILENAME,
    DEFAULT_MODELS,
    TARGET_IDS,
    PrimerConfig,
    TargetConfig,
)
from tick_runner import TARGET_EXECUTABLES
from window_rules import parse_user_datetime


def _optional_moment(text: str | None) -> datetime | None:
    """An operator-typed moment as UTC, or None; ValueError when it is not ISO 8601."""
    if text is None:
        return None
    return parse_user_datetime(text)


def validate_install_settings(
    *,
    poll_minutes: int,
    start_text: str | None,
    last_run_text: str | None,
    prompt: str,
    model: str | None,
    weekly_floor: float | None,
    enable: list[str] | None,
    now: datetime,
    which: Callable[[str], str | None],
    platform: str,
    err: TextIO,
) -> (
    tuple[datetime | None, datetime | None, frozenset[str], float, dict[str, str]]
    | None
):
    """Validate install options and locate every enabled target's CLI."""
    try:
        validate_poll_minutes(poll_minutes)
        start = _optional_moment(start_text)
        last_run = _optional_moment(last_run_text)
        validate_last_run(last_run, now)
        validate_prompt(prompt)
        if model is not None:
            validate_model(model)
        floor = validate_weekly_floor(weekly_floor) if weekly_floor is not None else 0.0
        enabled = frozenset(enable) if enable else frozenset({"claude"})
        binaries: dict[str, str] = {}
        for tid in TARGET_IDS:
            if tid in enabled:
                exe = TARGET_EXECUTABLES[tid]
                if exe not in binaries:
                    binaries[exe] = str(locate_cli(exe, which=which, platform=platform))
        return start, last_run, enabled, floor, binaries
    except ValueError as exc:
        print(f"ERROR: {exc}", file=err)
        return None


def build_installed_config(
    *,
    poll_minutes: int,
    start: datetime | None,
    enabled: frozenset[str],
    binaries: dict[str, str],
    model: str | None,
    prompt: str,
    weekly_floor: float,
) -> PrimerConfig:
    """Construct a v2 `PrimerConfig` from validated install settings."""
    targets = {
        tid: TargetConfig(
            enabled=tid in enabled,
            binary_path=binaries[TARGET_EXECUTABLES[tid]] if tid in enabled else None,
            model=(
                model if (tid in enabled and model is not None) else DEFAULT_MODELS[tid]
            ),
            prompt=prompt,
            weekly_floor=weekly_floor if tid in enabled else 0.0,
            show_usage=tid in enabled,
        )
        for tid in TARGET_IDS
    }
    return PrimerConfig(poll_minutes=poll_minutes, start=start, targets=targets)


#: Maximum accepted size for a recorded ``--ping-output-file`` (16 MiB).
_PING_OUTPUT_MAX_BYTES: Final = 16 * 1024 * 1024


def _is_valid_saved_binary(path_text: str, executable: str, platform: str) -> bool:
    """Whether *path_text* is an existing executable regular file passing CLI checks."""
    return (
        cli_binary_problem(path_text, executable=executable, platform=platform) is None
    )


def _resolve_target_binary(
    config: PrimerConfig,
    target_id: str,
    *,
    which: Callable[[str], str | None],
    platform: str,
) -> str:
    """Reuse a valid saved CLI path for *target_id*, or locate it on PATH."""
    exe = TARGET_EXECUTABLES[target_id]
    existing_path = config.targets[target_id].binary_path
    if existing_path is not None and _is_valid_saved_binary(
        existing_path, exe, platform
    ):
        return existing_path
    try:
        return str(locate_cli(exe, which=which, platform=platform))
    except ValueError:
        for tid in TARGET_IDS:
            if tid != target_id and TARGET_EXECUTABLES[tid] == exe:
                candidate = config.targets[tid].binary_path
                if candidate is not None and _is_valid_saved_binary(
                    candidate, exe, platform
                ):
                    return candidate
        raise


def apply_set_target(
    config: PrimerConfig,
    *,
    target_id: str,
    pings: bool | None,
    show_usage: bool | None,
    model: str | None,
    weekly_floor: float | None,
    which: Callable[[str], str | None],
    platform: str,
    err: TextIO,
) -> PrimerConfig | None:
    """Validate and apply one ``--mode set-target`` update, or None after reporting.

    *pings* and *show_usage* are each None when that setting was not given and stays as it
    is. Turning either on locates the target's CLI, which both of them run.
    """
    existing = config.targets[target_id]
    try:
        if model is not None:
            validate_model(model)
        floor = (
            validate_weekly_floor(weekly_floor)
            if weekly_floor is not None
            else existing.weekly_floor
        )
        binary_path = (
            _resolve_target_binary(config, target_id, which=which, platform=platform)
            if pings or show_usage
            else existing.binary_path
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=err)
        return None
    updated = replace(
        existing,
        enabled=existing.enabled if pings is None else pings,
        show_usage=existing.show_usage if show_usage is None else show_usage,
        binary_path=binary_path,
        model=model if model is not None else existing.model,
        weekly_floor=floor,
    )
    return replace(config, targets={**config.targets, target_id: updated})


def refuse_invalid_targets(
    config: PrimerConfig,
    selected_targets: tuple[str, ...],
    *,
    platform: str,
    err: TextIO,
) -> bool:
    """Whether any selected enabled target lacks a binary or records a batch shim.

    A target only shown is not refused: `usage_tick` records its read as failed instead,
    so it can never stop another target's pings.
    """
    for tid in selected_targets:
        tcfg = config.targets[tid]
        if not tcfg.enabled:
            continue
        if tcfg.binary_path is None:
            print(
                f"ERROR: enabled target {tid!r} has no binary_path in "
                f"{CONFIG_FILENAME}; open Primer Settings to choose a binary "
                "(Choose…) or choose Install",
                file=err,
            )
            return True
        problem = batch_shim_problem(
            tcfg.binary_path, platform, executable=TARGET_EXECUTABLES[tid]
        )
        if problem is not None:
            print(f"ERROR: recorded in {CONFIG_FILENAME}: {problem}", file=err)
            return True
    return False


def read_ping_output_file(path: Path, err: TextIO) -> str | None:
    """The recorded ping output in *path*, or None after reporting why it is unreadable."""
    try:
        raw = read_bytes_nofollow(path, max_bytes=_PING_OUTPUT_MAX_BYTES).data
    except OSError as exc:
        reason = exc.strerror or str(exc)
        print(f"ERROR: --ping-output-file cannot be read ({reason}): {path}", file=err)
        return None
    return raw.decode("utf-8", errors="replace")
