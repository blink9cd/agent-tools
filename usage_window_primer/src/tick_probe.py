"""Signed-out tick probe: check `claude auth status` before spending a full ping."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from ping_output import OUTCOME_SIGNED_OUT
from ping_runner import probe_auth_status
from process_run import Runner
from state_store import TargetState
from status_view import format_log_line


def probe_while_signed_out(
    claude_path: str,
    state: TargetState,
    state_dir: Path,
    now: datetime,
    *,
    runner: Runner,
    base_env: Mapping[str, str],
) -> tuple[bool | None, TargetState, str | None]:
    """Probe local auth state while paused; return ``(proceed, new_state, log_line)``.

    Returns:
        ``(True, state, None)`` when ``claude auth status`` reports ``loggedIn: true``
        (caller should send the recovery ping); ``(False, paused, None)`` when cleanly
        still signed out (no log spam); ``(None, paused, log_line)`` when the probe
        itself failed.
    """
    probe = probe_auth_status(claude_path, state_dir, runner=runner, base_env=base_env)
    if probe.logged_in is True:
        return True, state, None
    paused = replace(state, last_attempt_at=now)
    if probe.logged_in is False:
        return False, paused, None
    line = format_log_line(now, "claude", OUTCOME_SIGNED_OUT, None, probe.detail)
    return None, paused, line
