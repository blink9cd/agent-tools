"""Move a ``state.json`` or ``config.json`` that nothing can read out of the way.

``--mode set-state-aside`` and ``--mode reset-config``. A tick with no state file starts from
an empty one, so moving a bad one is all it takes to go on. Every tick needs a config, so a bad
or missing one is replaced by the defaults, with every target's pings and usage off: a reset
can never start sending. A bad file is kept beside the new one under a name of its own, and one
that reads well is never moved. Everything happens under the tick lock, so a running tick is
not disturbed.

The bad config gets its second name by a link, and the defaults then replace it in one step, so
a reset that is stopped or cannot write leaves the bad file where the tray offers to reset it.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from cli_modes import DEFAULT_POLL_MINUTES, EXIT_FAILED, EXIT_OK
from state_store import (
    CONFIG_FILENAME,
    DEFAULT_PROMPT,
    STATE_FILENAME,
    PrimerConfig,
    StoreError,
    load_config,
    load_state,
    save_config,
)
from status_html import write_status_html
from target_config_ops import build_installed_config
from tick_lock import run_exclusively
from tick_mode import EXIT_SKIPPED


def _candidate_paths(state_dir: Path, name: str, now: datetime) -> Iterator[Path]:
    """Yield dated backup paths beside *name* in *state_dir*, starting at *now*."""
    kind = name.removesuffix(".json")
    stem = f"{kind}.unreadable-{now.astimezone(UTC):%Y%m%dT%H%M%SZ}"
    yield state_dir / f"{stem}.json"
    number = 2
    while True:
        yield state_dir / f"{stem}-{number}.json"
        number += 1


def _move(state_dir: Path, name: str, now: datetime, err: TextIO) -> Path | None:
    """Move *name* aside atomically via hard-link+unlink (or rename fallback)."""
    source = state_dir / name
    for kept in _candidate_paths(state_dir, name, now):
        try:
            os.link(source, kept, follow_symlinks=False)
        except FileExistsError:
            continue
        except (OSError, NotImplementedError):
            if os.path.lexists(kept):
                continue
            # On linkless POSIX filesystems, os.rename can still overwrite an entry
            # created after the lexists check above; Windows raises FileExistsError.
            try:
                os.rename(source, kept)
            except FileExistsError:
                continue
            except OSError as exc:
                print(f"ERROR: cannot move {name} aside: {exc}", file=err)
                return None
            return kept
        try:
            os.unlink(source)
        except OSError as exc:
            with contextlib.suppress(OSError):
                os.unlink(kept)
            print(f"ERROR: cannot move {name} aside: {exc}", file=err)
            return None
        return kept
    return None  # pragma: no cover - _candidate_paths is unbounded


def set_state_aside(
    state_dir: Path, clock: Callable[[], datetime], *, out: TextIO, err: TextIO
) -> int:
    """Move an unreadable state file aside; `EXIT_SKIPPED` while a tick is running."""
    return run_exclusively(
        state_dir,
        lambda: _set_state_aside(state_dir, clock(), out, err),
        lambda: EXIT_SKIPPED,
        out=out,
        err=err,
    )


def _set_state_aside(state_dir: Path, now: datetime, out: TextIO, err: TextIO) -> int:
    """The move itself, under the lock; the exit code."""
    try:
        load_state(state_dir)
    except StoreError:
        kept = _move(state_dir, STATE_FILENAME, now, err)
    else:
        print(f"{STATE_FILENAME} can be read, so nothing was moved.", file=out)
        return EXIT_OK
    if kept is None:
        return EXIT_FAILED
    print(
        f"Moved {STATE_FILENAME} to {kept.name}; the next tick starts clean.", file=out
    )
    return EXIT_OK


def reset_config(
    state_dir: Path, clock: Callable[[], datetime], *, out: TextIO, err: TextIO
) -> int:
    """Put defaults in place of a config that is unreadable or missing.

    `EXIT_SKIPPED` while a tick runs.
    """
    return run_exclusively(
        state_dir,
        lambda: _reset_config(state_dir, clock(), out, err),
        lambda: EXIT_SKIPPED,
        out=out,
        err=err,
    )


def _reset_config(state_dir: Path, now: datetime, out: TextIO, err: TextIO) -> int:
    """The reset itself, under the lock; the exit code."""
    try:
        if load_config(state_dir) is not None:
            print(f"No unreadable {CONFIG_FILENAME}, so nothing was changed.", file=out)
            return EXIT_OK
    except StoreError:
        kept = _replace_config(state_dir, now, err)
        moved = None if kept is None else f"Moved {CONFIG_FILENAME} to {kept.name}"
    else:
        written = _write_defaults(state_dir, err)
        moved = f"Found no {CONFIG_FILENAME}" if written else None
    if moved is None:
        return EXIT_FAILED
    try:
        write_status_html(
            state_dir, _defaults(), load_state(state_dir), now=now, agent_enabled=None
        )
    except (StoreError, OSError) as exc:
        print(f"status.html was not drawn again: {exc}", file=err)
    print(
        f"{moved} and wrote the defaults, with every target's pings and usage off.",
        file=out,
    )
    return EXIT_OK


def _defaults() -> PrimerConfig:
    """The config a reset writes: nothing is pinged, and nothing is read."""
    return build_installed_config(
        poll_minutes=DEFAULT_POLL_MINUTES,
        start=None,
        enabled=frozenset(),
        binaries={},
        model=None,
        prompt=DEFAULT_PROMPT,
        weekly_floor=0.0,
    )


def _write_defaults(state_dir: Path, err: TextIO) -> bool:
    """Put the defaults in place of any config; whether it worked, after saying why not."""
    try:
        save_config(state_dir, _defaults())
    except OSError as exc:
        print(f"ERROR: cannot write {CONFIG_FILENAME}: {exc}", file=err)
        return False
    return True


def _replace_config(state_dir: Path, now: datetime, err: TextIO) -> Path | None:
    """Put the defaults in place of a bad config; where that one is now, or None."""
    config_file = state_dir / CONFIG_FILENAME
    for kept in _candidate_paths(state_dir, CONFIG_FILENAME, now):
        try:
            # A link's own second name, never its target's.
            os.link(config_file, kept, follow_symlinks=False)
        except FileExistsError:
            continue
        except (OSError, NotImplementedError):
            # A folder in its place, or a disk with no hard links.
            return _rename_and_replace(state_dir, now, err)
        if _write_defaults(state_dir, err):
            return kept
        # The bad file still has its own name; a second one that stays harms nothing.
        with contextlib.suppress(OSError):
            os.unlink(kept)
        return None
    return None  # pragma: no cover - _candidate_paths is unbounded


def _rename_and_replace(state_dir: Path, now: datetime, err: TextIO) -> Path | None:
    """`_replace_config` for a file that cannot be linked: renamed, and put back on failure."""
    kept = _move(state_dir, CONFIG_FILENAME, now, err)
    if kept is None or _write_defaults(state_dir, err):
        return kept
    try:
        os.rename(kept, state_dir / CONFIG_FILENAME)
    except OSError as exc:
        message = f"cannot put {CONFIG_FILENAME} back, so it is kept as {kept.name}"
        print(f"ERROR: {message}: {exc}", file=err)
    return None
