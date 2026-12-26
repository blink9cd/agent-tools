"""CLI test doubles: `Seams` wired to a scripted runner, a fixed clock and fake paths."""

from __future__ import annotations

import io
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT))
sys.path.insert(0, str(_TOOL_ROOT / "src"))

from _fakes import RunResult, ScriptedRunner  # noqa: E402 - import follows the sys.path bootstrap above
from state_store import (  # noqa: E402 - same bootstrap
    DEFAULT_MODELS,
    DEFAULT_PROMPT,
    EMPTY_TARGET_STATE,
    TARGET_IDS,
    PrimerConfig,
    PrimerState,
    TargetConfig,
    TargetState,
    save_config,
)
from usage_window_primer import Seams  # noqa: E402 - same bootstrap

# Four hours before _fakes.RESET_AT, so a ping at this moment reporting that window end
# reports one a real window can have, and the tick believes it.
FIXED_NOW = datetime(2026, 1, 1, 14, 0, tzinfo=UTC)
FAKE_CLAUDE = "/opt/fake/bin/claude"
FAKE_AGY = "/opt/fake/bin/agy"
FAKE_PYTHON = "/opt/fake/bin/python3"
# Owner-only, the mode install gives a state directory it creates.
PRIVATE_DIR_MODE = 0o700


def make_config(
    *,
    start: datetime | None = None,
    poll_minutes: int = 5,
    enabled: tuple[str, ...] = ("claude",),
    show_usage: tuple[str, ...] = (),
    claude_path: str | None = FAKE_CLAUDE,
    agy_path: str | None = FAKE_AGY,
    models: Mapping[str, str] | None = None,
    prompt: str = DEFAULT_PROMPT,
    weekly_floors: Mapping[str, float] | None = None,
) -> PrimerConfig:
    """Build a v2 `PrimerConfig` that pings *enabled* and reads *show_usage* targets.

    Reads default to off, so a suite about pings sees only the ping's own commands.
    """
    enabled_set = frozenset(enabled)
    model_map = {**DEFAULT_MODELS, **(models or {})}
    floor_map = weekly_floors or {}
    targets: dict[str, TargetConfig] = {}
    for tid in TARGET_IDS:
        is_on = tid in enabled_set
        shown = tid in show_usage
        path = claude_path if tid == "claude" else agy_path
        binary = path if is_on or shown else None
        targets[tid] = TargetConfig(
            enabled=is_on,
            binary_path=binary,
            model=model_map[tid],
            prompt=prompt,
            weekly_floor=floor_map.get(tid, 0.0),
            show_usage=shown,
        )
    return PrimerConfig(poll_minutes=poll_minutes, start=start, targets=targets)


def make_state(**overrides: TargetState) -> PrimerState:
    """Build a v2 `PrimerState` with *overrides* applied to named targets."""
    targets = {tid: overrides.get(tid, EMPTY_TARGET_STATE) for tid in TARGET_IDS}
    return PrimerState(targets=targets)


def make_seams(
    home: Path,
    answers: dict[tuple[str, str], list[RunResult]],
    *,
    now: datetime = FIXED_NOW,
    claude: str | None = FAKE_CLAUDE,
    agy: str | None = FAKE_AGY,
    platform: str = "darwin",
    environ: Mapping[str, str] | None = None,
    python: str = FAKE_PYTHON,
    awake_since: datetime | None = None,
) -> tuple[Seams, ScriptedRunner, io.StringIO, io.StringIO]:
    """Seams that touch nothing real, plus the runner and streams to assert on.

    *platform* defaults to darwin whatever the host is, so a suite reads the same on
    every machine; the state-dir guard alone ignores it and follows the real host, since
    it stats the real filesystem. *environ* adds variables to, or overrides, the fake
    PATH-only one.
    *python* is the interpreter install records; a test whose backend stats the folder
    around it passes a real one.
    """
    runner = ScriptedRunner(answers)
    out, err = io.StringIO(), io.StringIO()
    binaries = {"claude": claude, "agy": agy}
    seams = Seams(
        run=runner,
        now=lambda: now,
        which=lambda name: binaries.get(name),
        home=home,
        environ={"PATH": "/usr/bin", **(environ or {})},
        python=python,
        script="/opt/fake/usage_window_primer.py",
        out=out,
        err=err,
        platform=platform,
        # Likewise never written: an absent layout names no tray app, and the real tray's
        # layout.json is never read.
        tray_layout=lambda: home / "tray-layout.json",
        # No launcher: the direct form, and the real launcher's locate is never run.
        launcher=lambda: None,
        # Unknown unless a test says when: the real machine's own sleep is never read.
        awake_since=lambda: awake_since,
    )
    return seams, runner, out, err


def install_config(
    state_dir: Path,
    *,
    start: datetime | None = None,
    enabled: tuple[str, ...] = ("claude",),
    show_usage: tuple[str, ...] = (),
    claude_path: str | None = FAKE_CLAUDE,
    agy_path: str | None = FAKE_AGY,
    weekly_floors: Mapping[str, float] | None = None,
) -> None:
    """Record the config an install would have, without loading any agent.

    A missing state directory is made private, as install makes it, so a tick's
    ownership and mode check passes whatever the umask of the account running the tests.
    """
    state_dir.mkdir(mode=PRIVATE_DIR_MODE, parents=True, exist_ok=True)
    config = make_config(
        start=start,
        enabled=enabled,
        show_usage=show_usage,
        claude_path=claude_path,
        agy_path=agy_path,
        weekly_floors=weekly_floors,
    )
    save_config(state_dir, config)
