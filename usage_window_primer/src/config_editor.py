"""Validated, atomic configuration updates for ``usage_window_primer --mode set-config``.

Supports both direct named options (``--poll-minutes``, ``--start``, ``--prompt``,
``--target``, ``--state``, ``--show-usage``, ``--model``, ``--weekly-floor``) and a single bulk JSON payload
(``--config-json``) used by the in-app Settings editor to apply multi-field edits
atomically in one write.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime
from typing import TextIO

from install_checks import (
    cli_binary_problem,
    validate_model,
    validate_prompt,
    validate_weekly_floor,
)
from scheduler import validate_poll_minutes
from state_store import TARGET_IDS, PrimerConfig, TargetConfig, has_unsafe_character
from target_config_ops import _resolve_target_binary
from tick_runner import TARGET_EXECUTABLES
from window_rules import parse_user_datetime

CLEAR_START_TOKEN = "clear"
_TARGET_ID_SET = frozenset(TARGET_IDS)
_ALLOWED_TOP_KEYS = frozenset({"poll_minutes", "start", "targets"})
_ALLOWED_TARGET_KEYS = frozenset(
    {"enabled", "show_usage", "model", "prompt", "weekly_floor", "binary_path"}
)


def _parse_start_value(value: object) -> datetime | None:
    """Parse an optional start field: None, empty string, or ``clear`` clears; else ISO 8601."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("start must be an ISO 8601 string or null")
    stripped = value.strip()
    if not stripped or stripped.casefold() == CLEAR_START_TOKEN:
        return None
    return parse_user_datetime(stripped)


def _bool_field(target_id: str, raw: Mapping[object, object], key: str) -> bool | None:
    """``raw[key]`` as a boolean, or None when the field is absent."""
    if key not in raw:
        return None
    value = raw[key]
    if not isinstance(value, bool):
        raise ValueError(f"target {target_id!r} {key} must be a boolean")
    return value


def _validate_explicit_binary(target_id: str, raw_path: object, platform: str) -> str:
    """Validate an explicitly supplied CLI binary path for *target_id*."""
    if not isinstance(raw_path, str):
        raise ValueError(f"target {target_id!r} binary_path must be a string or null")
    if (
        not raw_path.strip()
        or raw_path.startswith("-")
        or has_unsafe_character(raw_path)
    ):
        raise ValueError(f"target {target_id!r} binary_path is invalid")
    exe = TARGET_EXECUTABLES[target_id]
    problem = cli_binary_problem(raw_path, executable=exe, platform=platform)
    if problem is not None:
        raise ValueError(f"target {target_id!r} binary_path: {problem}")
    return raw_path


def _update_target_from_mapping(
    existing: TargetConfig,
    target_id: str,
    raw: object,
    *,
    platform: str,
) -> tuple[TargetConfig, bool]:
    """Validate one target dictionary from ``--config-json`` against *existing*.

    Returns ``(updated_target, needs_binary_resolution)`` so callers can validate
    all targets and record explicit ``binary_path`` overrides before resolving
    auto-discovered binaries (keeping sibling reuse order-independent).
    """
    if not isinstance(raw, Mapping):
        raise ValueError(f"target {target_id!r} must be a JSON object")
    unknown = set(raw) - _ALLOWED_TARGET_KEYS
    if unknown:
        raise ValueError(
            f"target {target_id!r} has unknown field(s): {', '.join(sorted(unknown))}"
        )
    new_enabled = _bool_field(target_id, raw, "enabled")
    enabled = existing.enabled if new_enabled is None else new_enabled
    new_show_usage = _bool_field(target_id, raw, "show_usage")
    show_usage = existing.show_usage if new_show_usage is None else new_show_usage
    model = existing.model
    if "model" in raw:
        if not isinstance(raw["model"], str):
            raise ValueError(f"target {target_id!r} model must be a string")
        validate_model(raw["model"])
        model = raw["model"]
    prompt = existing.prompt
    if "prompt" in raw:
        if not isinstance(raw["prompt"], str):
            raise ValueError(f"target {target_id!r} prompt must be a string")
        validate_prompt(raw["prompt"])
        prompt = raw["prompt"]
    floor = existing.weekly_floor
    if "weekly_floor" in raw:
        floor = validate_weekly_floor(raw["weekly_floor"])
    needs_resolution = False
    explicit_clear = "binary_path" in raw and raw["binary_path"] is None
    if "binary_path" in raw and raw["binary_path"] is not None:
        binary_path: str | None = _validate_explicit_binary(
            target_id, raw["binary_path"], platform
        )
    elif enabled or show_usage:
        binary_path = None if explicit_clear else existing.binary_path
        needs_resolution = True
    elif explicit_clear:
        binary_path = None
    else:
        binary_path = existing.binary_path
    return (
        replace(
            existing,
            enabled=enabled,
            binary_path=binary_path,
            model=model,
            prompt=prompt,
            weekly_floor=floor,
            show_usage=show_usage,
        ),
        needs_resolution,
    )


def _apply_config_json(
    config: PrimerConfig,
    config_json: str,
    *,
    which: Callable[[str], str | None],
    platform: str,
) -> PrimerConfig:
    """Validate and apply a ``--config-json`` payload onto *config*."""
    try:
        parsed = json.loads(config_json)
    except (ValueError, RecursionError) as exc:
        raise ValueError(f"--config-json is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("--config-json must be a JSON object")
    unknown = set(parsed) - _ALLOWED_TOP_KEYS
    if unknown:
        raise ValueError(
            f"--config-json has unknown field(s): {', '.join(sorted(unknown))}"
        )
    if not parsed:
        raise ValueError("--config-json must contain at least one field to update")
    poll_minutes = config.poll_minutes
    if "poll_minutes" in parsed:
        raw_poll = parsed["poll_minutes"]
        if isinstance(raw_poll, bool) or not isinstance(raw_poll, int):
            raise ValueError("poll_minutes must be an integer")
        validate_poll_minutes(raw_poll)
        poll_minutes = raw_poll
    start = config.start
    if "start" in parsed:
        start = _parse_start_value(parsed["start"])
    targets = dict(config.targets)
    if "targets" in parsed:
        raw_targets = parsed["targets"]
        if not isinstance(raw_targets, dict):
            raise ValueError("targets must be a JSON object")
        needs_resolve: list[str] = []
        for tid, tdata in raw_targets.items():
            if tid not in _TARGET_ID_SET:
                raise ValueError(f"unknown target {tid!r}")
            updated_target, should_resolve = _update_target_from_mapping(
                targets[tid], tid, tdata, platform=platform
            )
            targets[tid] = updated_target
            if should_resolve:
                needs_resolve.append(tid)
        for tid in needs_resolve:
            resolved_path = _resolve_target_binary(
                replace(config, targets=targets),
                tid,
                which=which,
                platform=platform,
            )
            targets[tid] = replace(targets[tid], binary_path=resolved_path)
    return replace(config, poll_minutes=poll_minutes, start=start, targets=targets)


def _apply_flag_updates(
    config: PrimerConfig,
    *,
    poll_minutes: int | None,
    start_text: str | None,
    prompt: str | None,
    targets: list[str] | None,
    state_text: str | None,
    show_usage_text: str | None,
    model: str | None,
    weekly_floor: float | None,
    which: Callable[[str], str | None],
    platform: str,
) -> PrimerConfig:
    """Validate and apply individual named-option updates onto *config*."""
    if targets is not None and len(targets) != 1:
        raise ValueError("--mode set-config accepts at most one --target")
    target_id = targets[0] if targets else None
    if target_id is None and any(
        item is not None for item in (state_text, show_usage_text, model, weekly_floor)
    ):
        raise ValueError(
            "--state, --show-usage, --model, and --weekly-floor require --target in "
            "--mode set-config"
        )
    has_change = any(
        item is not None
        for item in (
            poll_minutes,
            start_text,
            prompt,
            state_text,
            show_usage_text,
            model,
            weekly_floor,
        )
    )
    if not has_change:
        raise ValueError(
            "--mode set-config requires --config-json or at least one setting option"
        )
    new_poll = config.poll_minutes
    if poll_minutes is not None:
        validate_poll_minutes(poll_minutes)
        new_poll = poll_minutes
    new_start = (
        _parse_start_value(start_text) if start_text is not None else config.start
    )
    new_targets = dict(config.targets)
    if prompt is not None:
        validate_prompt(prompt)
        if target_id is None:
            for tid in TARGET_IDS:
                new_targets[tid] = replace(new_targets[tid], prompt=prompt)
    if target_id is not None:
        existing = new_targets[target_id]
        enabled = existing.enabled if state_text is None else (state_text == "on")
        show_usage = (
            existing.show_usage if show_usage_text is None else show_usage_text == "on"
        )
        if model is not None:
            validate_model(model)
        floor = (
            validate_weekly_floor(weekly_floor)
            if weekly_floor is not None
            else existing.weekly_floor
        )
        binary_path = (
            _resolve_target_binary(config, target_id, which=which, platform=platform)
            if enabled or show_usage
            else existing.binary_path
        )
        new_targets[target_id] = replace(
            existing,
            enabled=enabled,
            binary_path=binary_path,
            model=model if model is not None else existing.model,
            prompt=prompt if prompt is not None else existing.prompt,
            weekly_floor=floor,
            show_usage=show_usage,
        )
    return replace(config, poll_minutes=new_poll, start=new_start, targets=new_targets)


def apply_set_config(
    config: PrimerConfig,
    *,
    config_json: str | None,
    poll_minutes: int | None,
    start_text: str | None,
    prompt: str | None,
    targets: list[str] | None,
    state_text: str | None,
    show_usage_text: str | None,
    model: str | None,
    weekly_floor: float | None,
    which: Callable[[str], str | None],
    platform: str,
    err: TextIO,
) -> PrimerConfig | None:
    """Validate and apply ``--mode set-config`` updates, returning None on error."""
    has_flag_update = any(
        item is not None
        for item in (
            poll_minutes,
            start_text,
            prompt,
            targets,
            state_text,
            show_usage_text,
            model,
            weekly_floor,
        )
    )
    try:
        if config_json is not None:
            if has_flag_update:
                raise ValueError(
                    "--config-json cannot be combined with individual setting options"
                )
            return _apply_config_json(
                config, config_json, which=which, platform=platform
            )
        return _apply_flag_updates(
            config,
            poll_minutes=poll_minutes,
            start_text=start_text,
            prompt=prompt,
            targets=targets,
            state_text=state_text,
            show_usage_text=show_usage_text,
            model=model,
            weekly_floor=weekly_floor,
            which=which,
            platform=platform,
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=err)
        return None
