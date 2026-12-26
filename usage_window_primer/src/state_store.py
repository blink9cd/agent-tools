"""The usage_window_primer tool's files under its state directory: config, state, and the log.

`config.json` is written by ``--mode install`` and ``--mode set-target``; `state.json` by
``--mode tick`` and by an install given ``--last-run``. Both are replaced atomically (written
to a temporary file in the same directory, then renamed over the original), because ``--mode status``
may read either while a tick is writing it. A file that exists but does not hold what
this tool wrote raises `StoreError` when read. ``--mode tick`` and ``--mode status``
never overwrite a corrupt file of either kind. ``--mode install`` is deliberately
asymmetric: it reads `state.json` and refuses a corrupt one, preserving the window
evidence, but replaces `config.json` without reading it.

Schema v2 stores per-target configuration and state under ``targets`` keyed by
`TARGET_IDS`. Reading a v1 file migrates its single-target fields into
``targets["claude"]`` in memory; saving always emits ``format: 2``.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from atomic_io import read_bytes_nofollow

from store_fields import (
    QUOTED_VALUE_MAX_CHARS as QUOTED_VALUE_MAX_CHARS,
)
from store_fields import (
    StoreError as StoreError,
)
from store_fields import (
    from_utc_iso as _from_utc_iso,
)
from store_fields import (
    has_unsafe_character as has_unsafe_character,
)
from store_fields import (
    optional_fraction as _optional_fraction,
)
from store_fields import (
    optional_safe_str as _optional_safe_str,
)
from store_fields import (
    optional_str as _optional_str,
)
from store_fields import (
    optional_weekly_floor as _optional_weekly_floor,
)
from store_fields import (
    quote_bounded as quote_bounded,
)
from store_fields import (
    require_bool as _require_bool,
)
from store_fields import (
    require_non_negative_int as _require_non_negative_int,
)
from store_fields import (
    require_poll_minutes as _require_poll_minutes,
)
from store_fields import (
    require_safe_str as _require_safe_str,
)
from store_fields import (
    to_utc_iso as to_utc_iso,
)
from usage_record import UsageRecord, parse_usage, usage_payload

CONFIG_FILENAME = "config.json"
STATE_FILENAME = "state.json"
LOG_FILENAME = "usage_window_primer.log"
JSON_FILE_MAX_BYTES = 1024 * 1024
LOG_FILE_MAX_BYTES = 4 * 1024 * 1024
SCHEMA_VERSION = 2
TARGET_IDS: tuple[str, ...] = ("claude", "agy_gemini", "agy_3p")
# Built-in names; target_names.display_name prefers the one a usage read found.
TARGET_DISPLAY_NAMES: dict[str, str] = {
    "claude": "Claude",
    "agy_gemini": "Gemini",
    "agy_3p": "Antigravity other models",
}
DEFAULT_MODELS: dict[str, str] = {
    "claude": "haiku",
    "agy_gemini": "gemini-4-hydrogen-low",
    "agy_3p": "claude-sonnet-5-5-low",
}
DEFAULT_PROMPT = "Reply with the single word: ok"
_TARGET_ID_SET = frozenset(TARGET_IDS)
# Caps the log (~3.5 days at 5-minute ticks).
LOG_MAX_LINES = 1000


@dataclass(frozen=True)
class TargetConfig:
    """Per-target settings recorded by ``--mode install``.

    ``enabled`` means "send pings" and ``show_usage`` means "read and show usage"; either
    may be on without the other.
    """

    enabled: bool
    binary_path: str | None
    model: str
    prompt: str
    weekly_floor: float = 0.0
    show_usage: bool = False


@dataclass(frozen=True)
class PrimerConfig:
    """What ``--mode install`` recorded across all targets."""

    poll_minutes: int
    start: datetime | None
    targets: dict[str, TargetConfig]
    format: int = SCHEMA_VERSION


@dataclass(frozen=True)
class TargetState:
    """What the ticks have established about one target's current window.

    ``last_ping_at`` is the last ping that did not fail, or the one ``--last-run``
    reported; ``last_attempt_at`` is the last ping, auth probe, or quota check this
    tool ran, whatever its outcome; ``signed_out_since`` is when the current signed-out
    pause began, and ``slow_since`` when the current run of timeouts did. The hour a run
    may last is counted from ``slow_counted_from`` when that is later (`check_gap`), and it
    means nothing without a ``slow_since``. ``failing_since`` is when the current run of
    failed pings began. Quota fields
    default to None when not observed. Every field but ``usage``, the last usage read,
    describes the pings.
    """

    window_ends_at: datetime | None
    window_end_source: str | None
    last_ping_at: datetime | None
    last_attempt_at: datetime | None
    last_outcome: str | None
    consecutive_failures: int
    signed_out_since: datetime | None
    five_hour_remaining: float | None = None
    weekly_remaining: float | None = None
    weekly_resets_at: datetime | None = None
    usage: UsageRecord | None = None
    slow_since: datetime | None = None
    slow_counted_from: datetime | None = None
    failing_since: datetime | None = None


@dataclass(frozen=True)
class PrimerState:
    """What the ticks have established across all targets."""

    targets: dict[str, TargetState]
    format: int = SCHEMA_VERSION


EMPTY_TARGET_STATE = TargetState(None, None, None, None, None, 0, None)
EMPTY_STATE = PrimerState(
    targets={target_id: EMPTY_TARGET_STATE for target_id in TARGET_IDS}
)


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Replace *path* with *data* so that no reader ever sees a partial file.

    A failed write removes its temporary file before re-raising: a fault that repeats on
    every unattended tick (a full disk) must not pile stray files up in the directory.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
            # Closed before the rename, and before any cleanup below: some platforms
            # refuse to rename or unlink a file that is still open.
            handle.close()
            os.replace(temporary, path)
        except BaseException:
            # After a failed write or flush, close() flushes the stuck buffer again and
            # fails the same way. That repeat carries nothing new, so it is suppressed:
            # it must neither skip the unlink nor replace the original error re-raised.
            with contextlib.suppress(OSError):
                handle.close()
            temporary.unlink(missing_ok=True)
            raise


def _write_json(path: Path, payload: dict[str, object]) -> None:
    """Atomically write *payload* as indented, key-sorted JSON."""
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    write_bytes_atomic(path, text.encode("utf-8"))


def _read_json_object(path: Path) -> dict[str, object] | None:
    """The JSON object in *path*; None when the file is absent; `StoreError` otherwise."""
    try:
        raw = read_bytes_nofollow(path, max_bytes=JSON_FILE_MAX_BYTES).data.decode(
            "utf-8"
        )
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise StoreError(f"{path}: {exc}") from exc
    try:
        value = json.loads(raw)
    # RecursionError: a file nested deeper than the decoder can descend is corrupt too,
    # and must be reported rather than crash the tick with a traceback.
    except (ValueError, RecursionError) as exc:
        raise StoreError(f"{path}: not valid JSON ({exc})") from exc
    if not isinstance(value, dict):
        raise StoreError(f"{path}: expected a JSON object")
    return value


def _require_targets_map(
    payload: Mapping[str, object], source: Path | str
) -> dict[str, Mapping[str, object]]:
    """Validate the v2 ``targets`` object and its per-target entries."""
    raw_targets = payload.get("targets")
    if not isinstance(raw_targets, dict):
        raise StoreError(
            f"{source}: 'targets' must be an object, found {quote_bounded(raw_targets)}"
        )
    validated: dict[str, Mapping[str, object]] = {}
    for target_id, entry in raw_targets.items():
        if not isinstance(target_id, str) or target_id not in _TARGET_ID_SET:
            raise StoreError(f"{source}: unknown target {quote_bounded(target_id)}")
        if not isinstance(entry, dict):
            raise StoreError(
                f"{source}: target {target_id!r} must be an object, "
                f"found {quote_bounded(entry)}"
            )
        validated[target_id] = entry
    return validated


def _is_format(fmt: object, expected: int) -> bool:
    """Whether *fmt* is the exact integer *expected* (never a bool)."""
    return not isinstance(fmt, bool) and fmt == expected


def _disabled_target_config(target_id: str, prompt: str) -> TargetConfig:
    """Default disabled `TargetConfig` for a target absent from a config file."""
    return TargetConfig(False, None, DEFAULT_MODELS[target_id], prompt, 0.0)


def _parse_target_config(
    payload: Mapping[str, object], source: Path | str
) -> TargetConfig:
    """Parse one target's v2 config object into `TargetConfig`."""
    enabled = _require_bool(payload, "enabled", source)
    return TargetConfig(
        enabled=enabled,
        binary_path=_optional_safe_str(payload, "binary_path", source),
        model=_require_safe_str(payload, "model", source),
        prompt=_require_safe_str(payload, "prompt", source),
        weekly_floor=_optional_weekly_floor(payload, "weekly_floor", source),
        # Absent in a file written before usage and pings were separate settings.
        show_usage=(
            _require_bool(payload, "show_usage", source)
            if "show_usage" in payload
            else enabled
        ),
    )


def parse_config(
    payload: Mapping[str, object], source: Path | str = CONFIG_FILENAME
) -> PrimerConfig:
    """Parse a v1 or v2 config payload into a v2 `PrimerConfig`."""
    fmt = payload.get("format")
    if fmt is None or _is_format(fmt, 1):
        start = _from_utc_iso(payload.get("start"), source)
        model = _require_safe_str(payload, "model", source)
        prompt = _require_safe_str(payload, "prompt", source)
        poll_minutes = _require_poll_minutes(payload, "poll_minutes", source)
        claude_path = _require_safe_str(payload, "claude_path", source)
        targets = {
            tid: (
                TargetConfig(True, claude_path, model, prompt, 0.0, True)
                if tid == "claude"
                else _disabled_target_config(tid, prompt)
            )
            for tid in TARGET_IDS
        }
        return PrimerConfig(poll_minutes, start, targets, SCHEMA_VERSION)
    if not _is_format(fmt, SCHEMA_VERSION):
        raise StoreError(f"{source}: unsupported config format {quote_bounded(fmt)}")
    start = _from_utc_iso(payload.get("start"), source)
    poll_minutes = _require_poll_minutes(payload, "poll_minutes", source)
    raw_targets = _require_targets_map(payload, source)
    targets = {
        tid: (
            _disabled_target_config(tid, DEFAULT_PROMPT)
            if tid not in raw_targets
            else _parse_target_config(raw_targets[tid], source)
        )
        for tid in TARGET_IDS
    }
    return PrimerConfig(poll_minutes, start, targets, SCHEMA_VERSION)


def _parse_target_state(
    payload: Mapping[str, object], source: Path | str
) -> TargetState:
    """Parse one target's state object into `TargetState`."""
    return TargetState(
        window_ends_at=_from_utc_iso(payload.get("window_ends_at"), source),
        window_end_source=_optional_str(payload, "window_end_source", source),
        last_ping_at=_from_utc_iso(payload.get("last_ping_at"), source),
        # Optional on read: a state.json written before these keys existed lacks them.
        last_attempt_at=_from_utc_iso(payload.get("last_attempt_at"), source),
        last_outcome=_optional_str(payload, "last_outcome", source),
        consecutive_failures=_require_non_negative_int(
            payload, "consecutive_failures", source
        ),
        signed_out_since=_from_utc_iso(payload.get("signed_out_since"), source),
        five_hour_remaining=_optional_fraction(payload, "five_hour_remaining", source),
        weekly_remaining=_optional_fraction(payload, "weekly_remaining", source),
        weekly_resets_at=_from_utc_iso(payload.get("weekly_resets_at"), source),
        usage=parse_usage(payload.get("usage"), source),
        # Absent in a file written before a timeout was told apart from a failure.
        slow_since=_from_utc_iso(payload.get("slow_since"), source),
        # Absent in a file written before a gap in checking was told apart from slowness.
        slow_counted_from=_from_utc_iso(payload.get("slow_counted_from"), source),
        # Absent in a file written before a run of failures was told from the next one.
        failing_since=_from_utc_iso(payload.get("failing_since"), source),
    )


def parse_state(
    payload: Mapping[str, object], source: Path | str = STATE_FILENAME
) -> PrimerState:
    """Parse a v1 or v2 state payload into a v2 `PrimerState`."""
    fmt = payload.get("format")
    if fmt is None or _is_format(fmt, 1):
        claude_state = _parse_target_state(payload, source)
        targets = {
            tid: (claude_state if tid == "claude" else EMPTY_TARGET_STATE)
            for tid in TARGET_IDS
        }
        return PrimerState(targets=targets, format=SCHEMA_VERSION)
    if not _is_format(fmt, SCHEMA_VERSION):
        raise StoreError(f"{source}: unsupported state format {quote_bounded(fmt)}")
    raw_targets = _require_targets_map(payload, source)
    targets = {
        tid: (
            _parse_target_state(raw_targets[tid], source)
            if tid in raw_targets
            else EMPTY_TARGET_STATE
        )
        for tid in TARGET_IDS
    }
    return PrimerState(targets=targets, format=SCHEMA_VERSION)


def save_config(state_dir: Path, config: PrimerConfig) -> None:
    """Atomically record *config* in the state directory as schema v2."""
    targets = {
        tid: {
            "enabled": t.enabled,
            "binary_path": t.binary_path,
            "model": t.model,
            "prompt": t.prompt,
            "weekly_floor": t.weekly_floor,
            "show_usage": t.show_usage,
        }
        for tid, t in config.targets.items()
    }
    payload: dict[str, object] = {
        "format": SCHEMA_VERSION,
        "poll_minutes": config.poll_minutes,
        "start": to_utc_iso(config.start),
        "targets": targets,
    }
    _write_json(state_dir / CONFIG_FILENAME, payload)


def load_config(state_dir: Path) -> PrimerConfig | None:
    """The recorded config; None when no install has run; `StoreError` when corrupt."""
    path = state_dir / CONFIG_FILENAME
    payload = _read_json_object(path)
    return None if payload is None else parse_config(payload, path)


def save_state(state_dir: Path, state: PrimerState) -> None:
    """Atomically record *state* in the state directory as schema v2."""
    targets = {
        tid: {
            "window_ends_at": to_utc_iso(t.window_ends_at),
            "window_end_source": t.window_end_source,
            "last_ping_at": to_utc_iso(t.last_ping_at),
            "last_attempt_at": to_utc_iso(t.last_attempt_at),
            "last_outcome": t.last_outcome,
            "consecutive_failures": t.consecutive_failures,
            "signed_out_since": to_utc_iso(t.signed_out_since),
            "five_hour_remaining": t.five_hour_remaining,
            "weekly_remaining": t.weekly_remaining,
            "weekly_resets_at": to_utc_iso(t.weekly_resets_at),
            "usage": usage_payload(t.usage),
            "slow_since": to_utc_iso(t.slow_since),
            "slow_counted_from": to_utc_iso(t.slow_counted_from),
            "failing_since": to_utc_iso(t.failing_since),
        }
        for tid, t in state.targets.items()
    }
    _write_json(
        state_dir / STATE_FILENAME, {"format": SCHEMA_VERSION, "targets": targets}
    )


def load_state(state_dir: Path) -> PrimerState:
    """The recorded state; `EMPTY_STATE` before any tick; `StoreError` when corrupt."""
    path = state_dir / STATE_FILENAME
    payload = _read_json_object(path)
    if payload is None:
        return PrimerState(targets={tid: EMPTY_TARGET_STATE for tid in TARGET_IDS})
    return parse_state(payload, path)


def append_log(state_dir: Path, line: str, max_lines: int = LOG_MAX_LINES) -> None:
    """Append *line* to the log, keeping only the newest *max_lines* lines."""
    path = state_dir / LOG_FILENAME
    try:
        raw = read_bytes_nofollow(path, max_bytes=LOG_FILE_MAX_BYTES).data
        existing = raw.decode("utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        existing = []
    kept = [*existing, line][-max_lines:]
    # Replacement, as on the read above: a log line quotes untrusted CLI text, whose JSON
    # escapes can decode to a lone surrogate that strict UTF-8 cannot encode.
    text = "\n".join(kept) + "\n"
    write_bytes_atomic(path, text.encode("utf-8", errors="replace"))
