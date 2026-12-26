"""Signed-out tick probe: check `claude auth status` before spending a full ping."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from ping_output import OUTCOME_SIGNED_OUT, OUTCOME_TIMED_OUT, PingOutcome
from ping_runner import probe_auth_status
from process_run import Runner
from state_store import TargetState
from status_view import format_log_line
from window_rules import apply_outcome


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
        still signed out (no log spam); ``(False, slower, log_line)`` when the probe
        timed out, which keeps the pause and counts the try; ``(None, failed, log_line)``
        when the probe itself failed, which counts a try with no ``slow_since``.
    """
    probe = probe_auth_status(claude_path, state_dir, runner=runner, base_env=base_env)
    if probe.logged_in is True:
        return True, state, None
    if probe.logged_in is False:
        # Any answer ends a run of tries that got none.
        paused = replace(
            state, last_attempt_at=now, consecutive_failures=0, slow_since=None
        )
        return False, paused, None
    line = format_log_line(now, "claude", OUTCOME_SIGNED_OUT, None, probe.detail)
    if probe.timed_out:
        slow = PingOutcome(OUTCOME_TIMED_OUT, None, probe.detail)
        return False, apply_outcome(state, slow, now), line
    # The count without a slow_since is how `slow_rule.is_tick_failed` knows this result
    # from the file, so a tick skipped after it exits as failed too.
    failed = replace(
        state,
        last_attempt_at=now,
        consecutive_failures=state.consecutive_failures + 1,
        slow_since=None,
    )
    return None, failed, line
