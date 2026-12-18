"""Multi-target tick orchestration for `usage_window_primer`.

Runs each selected enabled target independently (continue-on-error): a single shared
``agy usage --json`` read serves both Antigravity targets, ``agy --print`` follows
``act -> confirm`` with a follow-up usage read, weekly floors skip priming without
counting failures, and state/logs/``status.html`` are persisted before any alert runs.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Final, TextIO

from agy_output import AGY_3P_TARGET, AGY_GEMINI_TARGET, AgyUsageSnapshot
from agy_runner import run_agy_ping, run_agy_usage
from failure_alert import notify_transition
from ping_output import (
    OUTCOME_FAILED,
    OUTCOME_LIMITED,
    OUTCOME_OK,
    OUTCOME_SIGNED_OUT,
    PingOutcome,
    parse_ping_output,
)
from ping_runner import run_ping
from process_run import Runner
from state_store import (
    PrimerConfig,
    PrimerState,
    TargetConfig,
    TargetState,
    append_log,
    save_state,
)
from status_html import write_status_html
from status_view import format_log_line
from tick_probe import probe_while_signed_out
from window_rules import (
    OUTCOME_WEEKLY_GUARDED,
    SOURCE_ESTIMATED,
    SOURCE_SERVER,
    TickAction,
    apply_outcome,
    apply_weekly_guard,
    decide_tick,
    is_weekly_guarded,
    trusted_window_end,
)

#: Maps each target ID to the CLI executable name it invokes.
TARGET_EXECUTABLES: Final[dict[str, str]] = {
    "claude": "claude",
    AGY_GEMINI_TARGET: "agy",
    AGY_3P_TARGET: "agy",
}
AGY_TARGET_IDS: Final[frozenset[str]] = frozenset({AGY_GEMINI_TARGET, AGY_3P_TARGET})
_PERCENT_SCALE: Final = 100


@dataclass(frozen=True)
class TickContext:
    """Per-tick runtime inputs and injected seams."""

    state_dir: Path
    now: datetime
    run: Runner
    environ: Mapping[str, str]
    platform: str
    err: TextIO
    recorded_claude_output: str | None = None


@dataclass(frozen=True)
class _TargetTickResult:
    """Outcome of running one target inside a multi-target tick."""

    new_state: TargetState
    changed: bool
    failed: bool
    log_line: str | None
    alert_detail: str | None


def _tick_claude(
    tcfg: TargetConfig, before: TargetState, ctx: TickContext
) -> _TargetTickResult:
    """Run one Claude CLI target tick."""
    if decide_tick(ctx.now, None, before.window_ends_at) is not TickAction.PING:
        return _TargetTickResult(before, False, False, None, None)
    assert tcfg.binary_path is not None
    if before.last_outcome == OUTCOME_SIGNED_OUT and ctx.recorded_claude_output is None:
        probed, updated, probe_log = probe_while_signed_out(
            tcfg.binary_path,
            before,
            ctx.state_dir,
            ctx.now,
            runner=ctx.run,
            base_env=ctx.environ,
        )
        if probed is not True:
            return _TargetTickResult(updated, True, probed is None, probe_log, None)
    if ctx.recorded_claude_output is None:
        raw = run_ping(
            tcfg.binary_path,
            tcfg.model,
            tcfg.prompt,
            ctx.state_dir,
            runner=ctx.run,
            base_env=ctx.environ,
        )
    else:
        raw = parse_ping_output(ctx.recorded_claude_output)
    outcome = trusted_window_end(raw, ctx.now)
    after = apply_outcome(before, outcome, ctx.now)
    log_line = format_log_line(
        ctx.now, "claude", outcome.kind, outcome.resets_at, outcome.detail
    )
    return _TargetTickResult(
        after, True, outcome.kind == OUTCOME_FAILED, log_line, outcome.detail
    )


def _tick_agy_target(
    tid: str,
    tcfg: TargetConfig,
    before: TargetState,
    snapshot: AgyUsageSnapshot,
    ctx: TickContext,
) -> _TargetTickResult:
    """Run one Antigravity target tick using the shared *snapshot*."""
    if snapshot.outcome == OUTCOME_SIGNED_OUT:
        after = apply_outcome(
            before, PingOutcome(OUTCOME_SIGNED_OUT, None, snapshot.detail), ctx.now
        )
        entering = before.last_outcome != OUTCOME_SIGNED_OUT
        log_line = (
            format_log_line(ctx.now, tid, OUTCOME_SIGNED_OUT, None, snapshot.detail)
            if entering
            else None
        )
        return _TargetTickResult(after, True, False, log_line, snapshot.detail)
    if snapshot.outcome == OUTCOME_FAILED:
        after = apply_outcome(
            before, PingOutcome(OUTCOME_FAILED, None, snapshot.detail), ctx.now
        )
        log_line = format_log_line(ctx.now, tid, OUTCOME_FAILED, None, snapshot.detail)
        return _TargetTickResult(after, True, True, log_line, snapshot.detail)

    bucket = snapshot.buckets.get(tid)
    if bucket is None:
        detail = f"missing bucket for {tid} in agy usage output"
        after = apply_outcome(
            before, PingOutcome(OUTCOME_FAILED, None, detail), ctx.now
        )
        log_line = format_log_line(ctx.now, tid, OUTCOME_FAILED, None, detail)
        return _TargetTickResult(after, True, True, log_line, detail)

    if bucket.five_hour_resets_at is not None:
        after = replace(
            before,
            window_ends_at=bucket.five_hour_resets_at,
            window_end_source=SOURCE_SERVER,
            last_outcome=OUTCOME_OK,
            consecutive_failures=0,
            signed_out_since=None,
            five_hour_remaining=bucket.five_hour_remaining,
            weekly_remaining=bucket.weekly_remaining,
            weekly_resets_at=bucket.weekly_resets_at,
        )
        return _TargetTickResult(
            after, after != before, False, None, "window already open"
        )

    if (
        before.window_end_source == SOURCE_ESTIMATED
        and decide_tick(ctx.now, None, before.window_ends_at) is not TickAction.PING
    ):
        after = replace(
            before,
            five_hour_remaining=bucket.five_hour_remaining,
            weekly_remaining=bucket.weekly_remaining,
            weekly_resets_at=bucket.weekly_resets_at,
        )
        return _TargetTickResult(after, after != before, False, None, None)

    if is_weekly_guarded(bucket.weekly_remaining, tcfg.weekly_floor):
        assert bucket.weekly_remaining is not None
        after = apply_weekly_guard(
            before,
            checked_at=ctx.now,
            five_hour_remaining=bucket.five_hour_remaining,
            weekly_remaining=bucket.weekly_remaining,
            weekly_resets_at=bucket.weekly_resets_at,
        )
        detail = (
            f"weekly remaining {round(bucket.weekly_remaining * _PERCENT_SCALE)}% "
            f"<= floor {round(tcfg.weekly_floor * _PERCENT_SCALE)}%"
        )
        log_line = (
            format_log_line(ctx.now, tid, OUTCOME_WEEKLY_GUARDED, None, detail)
            if before.last_outcome != OUTCOME_WEEKLY_GUARDED
            else None
        )
        return _TargetTickResult(after, True, False, log_line, None)

    assert tcfg.binary_path is not None
    raw = run_agy_ping(
        ctx.run,
        tcfg.binary_path,
        model=tcfg.model,
        prompt=tcfg.prompt,
        cwd=ctx.state_dir,
    )
    five_rem = bucket.five_hour_remaining
    week_rem = bucket.weekly_remaining
    week_res = bucket.weekly_resets_at
    if raw.kind in (OUTCOME_OK, OUTCOME_LIMITED):
        confirm = run_agy_usage(
            ctx.run, tcfg.binary_path, cwd=ctx.state_dir, now=ctx.now
        )
        confirmed = confirm.buckets.get(tid) if confirm.outcome == "ok" else None
        if confirmed is not None:
            five_rem = confirmed.five_hour_remaining
            week_rem = confirmed.weekly_remaining
            week_res = confirmed.weekly_resets_at
            if confirmed.five_hour_resets_at is not None:
                raw = replace(raw, resets_at=confirmed.five_hour_resets_at)
    outcome = trusted_window_end(raw, ctx.now)
    after = replace(
        apply_outcome(before, outcome, ctx.now),
        five_hour_remaining=five_rem,
        weekly_remaining=week_rem,
        weekly_resets_at=week_res,
    )
    log_line = format_log_line(
        ctx.now, tid, outcome.kind, outcome.resets_at, outcome.detail
    )
    return _TargetTickResult(
        after, True, outcome.kind == OUTCOME_FAILED, log_line, outcome.detail
    )


def run_targets_tick(
    config: PrimerConfig,
    state: PrimerState,
    selected_targets: tuple[str, ...],
    ctx: TickContext,
) -> bool:
    """Run one tick across *selected_targets*; return True if any target failed."""
    if config.start is not None and ctx.now < config.start:
        return False
    active = [tid for tid in selected_targets if config.targets[tid].enabled]
    agy_active = [tid for tid in active if tid in AGY_TARGET_IDS]
    shared_snapshot: AgyUsageSnapshot | None = None
    if agy_active:
        agy_path = config.targets[agy_active[0]].binary_path
        assert agy_path is not None
        shared_snapshot = run_agy_usage(
            ctx.run, agy_path, cwd=ctx.state_dir, now=ctx.now
        )

    new_targets = dict(state.targets)
    state_changed = False
    any_failed = False
    log_lines: list[str] = []
    alerts: list[tuple[TargetState, TargetState, str, str]] = []

    for tid in active:
        tcfg = config.targets[tid]
        before = state.targets[tid]
        if tid == "claude":
            res = _tick_claude(tcfg, before, ctx)
        else:
            assert shared_snapshot is not None
            res = _tick_agy_target(tid, tcfg, before, shared_snapshot, ctx)
        if res.changed:
            new_targets[tid] = res.new_state
            state_changed = True
        if res.failed:
            any_failed = True
        if res.log_line is not None:
            log_lines.append(res.log_line)
        if res.alert_detail is not None:
            alerts.append((before, res.new_state, res.alert_detail, tid))

    if state_changed:
        new_state = PrimerState(targets=new_targets)
        save_state(ctx.state_dir, new_state)
        for line in log_lines:
            append_log(ctx.state_dir, line)
        write_status_html(ctx.state_dir, config, new_state, now=ctx.now)

    # Last, after the record: a notification that hangs or fails never costs state/logs.
    for before, after, detail, tid in alerts:
        notify_transition(
            before,
            after,
            detail,
            run=ctx.run,
            platform=ctx.platform,
            err=ctx.err,
            target_id=tid,
        )
    return any_failed
