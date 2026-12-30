"""Multi-target tick orchestration for `usage_window_primer`.

Pings each selected enabled target independently (continue-on-error): a single shared
``agy usage --json`` read serves both Antigravity targets, ``agy --print`` follows
``act -> confirm`` with a follow-up usage read, weekly floors skip priming without
counting failures, and state/logs/``status.html`` are persisted before any alert runs.
Usage reads (`usage_tick`) touch only each target's ``usage``; the Claude one, which starts
a CLI of its own, runs once everything else is recorded.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Final, TextIO

from agy_output import AGY_3P_TARGET, AGY_GEMINI_TARGET, AgyUsageSnapshot
from agy_runner import run_agy_ping, run_agy_usage
from check_gap import count_after_gap
from failure_alert import notify_transition
from ping_output import (
    OUTCOME_FAILED,
    OUTCOME_LIMITED,
    OUTCOME_OK,
    OUTCOME_SIGNED_OUT,
    OUTCOME_TIMED_OUT,
    PingOutcome,
    parse_ping_output,
)
from ping_runner import run_ping
from process_run import Runner
from slow_rule import is_tick_failed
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
import tray_view
from usage_record import UsageRecord
from usage_tick import (
    claude_usage_record,
    is_claude_read_due,
    shared_agy_cli,
    usage_from_snapshot,
)
from window_rules import (
    OUTCOME_WEEKLY_GUARDED,
    SOURCE_ESTIMATED,
    SOURCE_SERVER,
    TickAction,
    apply_outcome,
    apply_resumed_ping,
    apply_weekly_guard,
    decide_tick,
    end_pause,
    is_weekly_guarded,
    settle_open_window,
    trusted_window_end,
    with_failing_since,
)

#: Maps each target ID to the CLI executable name it invokes.
TARGET_EXECUTABLES: Final[dict[str, str]] = {
    "claude": "claude",
    AGY_GEMINI_TARGET: "agy",
    AGY_3P_TARGET: "agy",
}
AGY_TARGET_IDS: Final[frozenset[str]] = frozenset({AGY_GEMINI_TARGET, AGY_3P_TARGET})
_PERCENT_SCALE: Final = 100
_WINDOW_OPEN_DETAIL: Final = "window already open"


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
    awake_since: datetime | None = None
    force_usage_on_error: bool = False
    agent_enabled: bool | None = None


@dataclass(frozen=True)
class _TargetTickResult:
    """Outcome of running one target inside a multi-target tick."""

    new_state: TargetState
    changed: bool
    failed: bool
    log_line: str | None
    alert_detail: str | None
    confirmed_snapshot: AgyUsageSnapshot | None = None


def _tick_claude(
    tcfg: TargetConfig, before: TargetState, ctx: TickContext
) -> _TargetTickResult:
    """Run one Claude CLI target tick."""
    if decide_tick(ctx.now, None, before.window_ends_at) is not TickAction.PING:
        settled = settle_open_window(before)
        return _TargetTickResult(
            settled, settled != before, False, None, _WINDOW_OPEN_DETAIL
        )
    assert tcfg.binary_path is not None
    apply_ping = apply_outcome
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
        apply_ping = apply_resumed_ping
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
    after = apply_ping(before, outcome, ctx.now)
    log_line = format_log_line(
        ctx.now, "claude", outcome.kind, outcome.resets_at, outcome.detail
    )
    return _TargetTickResult(
        after, True, is_tick_failed(after, ctx.now), log_line, outcome.detail
    )


def _tick_unread_agy(
    tid: str, before: TargetState, snapshot: AgyUsageSnapshot, ctx: TickContext
) -> _TargetTickResult:
    """The tick of a target whose shared read ended in anything but an answer."""
    kind, detail = snapshot.outcome, snapshot.detail
    paused = before.last_outcome == OUTCOME_SIGNED_OUT
    after = apply_outcome(before, PingOutcome(kind, None, detail), ctx.now)
    if paused and kind == OUTCOME_SIGNED_OUT:
        return _TargetTickResult(after, True, False, None, detail)
    # A slow read did not learn whether the account is back, so its line names the pause.
    logged = OUTCOME_SIGNED_OUT if paused and kind == OUTCOME_TIMED_OUT else kind
    log_line = format_log_line(ctx.now, tid, logged, None, detail)
    return _TargetTickResult(
        after, True, is_tick_failed(after, ctx.now), log_line, detail
    )


def _tick_agy_target(
    tid: str,
    tcfg: TargetConfig,
    before: TargetState,
    snapshot: AgyUsageSnapshot,
    ctx: TickContext,
) -> _TargetTickResult:
    """Run one Antigravity target tick using the shared *snapshot*."""
    if snapshot.outcome != OUTCOME_OK:
        return _tick_unread_agy(tid, before, snapshot, ctx)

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
            slow_since=None,
        )
        return _TargetTickResult(
            after, after != before, False, None, _WINDOW_OPEN_DETAIL
        )

    if (
        before.window_end_source == SOURCE_ESTIMATED
        and decide_tick(ctx.now, None, before.window_ends_at) is not TickAction.PING
    ):
        after = replace(
            settle_open_window(end_pause(before)),
            five_hour_remaining=bucket.five_hour_remaining,
            weekly_remaining=bucket.weekly_remaining,
            weekly_resets_at=bucket.weekly_resets_at,
        )
        return _TargetTickResult(
            after, after != before, False, None, _WINDOW_OPEN_DETAIL
        )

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
        guard_line = (
            format_log_line(ctx.now, tid, OUTCOME_WEEKLY_GUARDED, None, detail)
            if before.last_outcome != OUTCOME_WEEKLY_GUARDED
            else None
        )
        return _TargetTickResult(after, True, False, guard_line, None)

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
    confirmed_snapshot: AgyUsageSnapshot | None = None
    if raw.kind in (OUTCOME_OK, OUTCOME_LIMITED):
        confirm = run_agy_usage(
            ctx.run, tcfg.binary_path, cwd=ctx.state_dir, now=ctx.now
        )
        if confirm.outcome == OUTCOME_OK and confirm.buckets:
            confirmed_snapshot = confirm
        confirmed = confirm.buckets.get(tid) if confirm.outcome == OUTCOME_OK else None
        if confirmed is not None:
            five_rem = confirmed.five_hour_remaining
            week_rem = confirmed.weekly_remaining
            week_res = confirmed.weekly_resets_at
            if confirmed.five_hour_resets_at is not None:
                raw = replace(raw, resets_at=confirmed.five_hour_resets_at)
    outcome = trusted_window_end(raw, ctx.now)
    after = replace(
        apply_resumed_ping(before, outcome, ctx.now),
        five_hour_remaining=five_rem,
        weekly_remaining=week_rem,
        weekly_resets_at=week_res,
    )
    log_line = format_log_line(
        ctx.now, tid, outcome.kind, outcome.resets_at, outcome.detail
    )
    return _TargetTickResult(
        after,
        True,
        is_tick_failed(after, ctx.now),
        log_line,
        outcome.detail,
        confirmed_snapshot=confirmed_snapshot,
    )


def _pinged_targets(
    config: PrimerConfig, selected: tuple[str, ...], now: datetime
) -> list[str]:
    """The *selected* targets a tick at *now* pings: none before the config's start."""
    started = config.start is None or now >= config.start
    return [tid for tid in selected if started and config.targets[tid].enabled]


def is_recorded_tick_failed(
    config: PrimerConfig,
    state: PrimerState,
    selected: tuple[str, ...],
    ctx: TickContext,
) -> bool:
    """Whether a tick that left *state* would have exited as failed, judged now."""
    shown = count_after_gap(state, ctx.awake_since, config.poll_minutes)
    return any(
        is_tick_failed(shown.targets[tid], ctx.now)
        for tid in _pinged_targets(config, selected, ctx.now)
    )


def _read_shared_agy(
    config: PrimerConfig, pinged: list[str], shown: list[str], ctx: TickContext
) -> AgyUsageSnapshot | None:
    """The one ``agy usage --json`` read serving *pinged* and *shown*, or None if unread."""
    agy_path = shared_agy_cli(
        config,
        [tid for tid in pinged if tid in AGY_TARGET_IDS],
        [tid for tid in shown if tid in AGY_TARGET_IDS],
        platform=ctx.platform,
    )
    if agy_path is None:
        return None
    return run_agy_usage(ctx.run, agy_path, cwd=ctx.state_dir, now=ctx.now)


def _ping_targets(
    config: PrimerConfig,
    state: PrimerState,
    pinged: list[str],
    snapshot: AgyUsageSnapshot | None,
    ctx: TickContext,
) -> dict[str, _TargetTickResult]:
    """Run every *pinged* target's tick, keyed by target ID."""
    results: dict[str, _TargetTickResult] = {}
    for tid in pinged:
        tcfg, before = config.targets[tid], state.targets[tid]
        if tid == "claude":
            result = _tick_claude(tcfg, before, ctx)
        else:
            # A pinged agy target always has a CLI, so the shared read always ran.
            assert snapshot is not None
            result = _tick_agy_target(tid, tcfg, before, snapshot, ctx)
        after = with_failing_since(before, result.new_state, ctx.now)
        results[tid] = replace(result, new_state=after)
    return results


def _shared_usage(
    state: PrimerState,
    shown: list[str],
    snapshot: AgyUsageSnapshot | None,
    ctx: TickContext,
) -> dict[str, UsageRecord]:
    """The usage record of every *shown* Antigravity target, from the read already made."""
    return {
        tid: usage_from_snapshot(tid, state.targets[tid].usage, snapshot, ctx.now)
        for tid in shown
        if tid in AGY_TARGET_IDS
    }


def _claude_usage(
    config: PrimerConfig, state: PrimerState, shown: list[str], ctx: TickContext
) -> dict[str, UsageRecord]:
    """Claude's new usage record when it is *shown* and due a read, else nothing."""
    before = state.targets["claude"].usage
    # A tick classifying a recorded ping is a hand check: it runs no claude at all.
    if (
        "claude" not in shown
        or ctx.recorded_claude_output is not None
        or not is_claude_read_due(
            before, ctx.now, force_on_error=ctx.force_usage_on_error
        )
    ):
        return {}
    record = claude_usage_record(
        config.targets["claude"],
        before,
        ctx.state_dir,
        now=ctx.now,
        runner=ctx.run,
        environ=ctx.environ,
        platform=ctx.platform,
    )
    return {"claude": record}


def _merged_targets(
    state: PrimerState,
    results: Mapping[str, _TargetTickResult],
    usage: Mapping[str, UsageRecord],
) -> dict[str, TargetState]:
    """Every target's new state: its ping fields from *results*, its usage from *usage*."""
    merged = dict(state.targets)
    merged.update({tid: res.new_state for tid, res in results.items() if res.changed})
    for tid, record in usage.items():
        merged[tid] = replace(merged[tid], usage=record)
    return merged


def _persist(
    config: PrimerConfig,
    state: PrimerState,
    results: Mapping[str, _TargetTickResult],
    ctx: TickContext,
) -> bool:
    """Save *state*, log each of *results*, and redraw the page; True if log/HTML failed."""
    save_state(ctx.state_dir, state)
    had_error = False
    for res in results.values():
        if res.log_line is not None:
            try:
                append_log(ctx.state_dir, res.log_line)
            except OSError as exc:
                print(f"ERROR: could not append log: {exc}", file=ctx.err)
                had_error = True
    try:
        write_status_html(
            ctx.state_dir, config, state, now=ctx.now, agent_enabled=ctx.agent_enabled
        )
    except OSError as exc:
        print(f"ERROR: could not write status page: {exc}", file=ctx.err)
        had_error = True
    return had_error


def _notify_results(
    state: PrimerState,
    after: Mapping[str, TargetState],
    results: Mapping[str, _TargetTickResult],
    ctx: TickContext,
) -> None:
    """Send whatever alert each target's ping owes."""
    for tid, res in results.items():
        if res.alert_detail is None:
            continue
        notify_transition(
            state.targets[tid],
            after[tid],
            res.alert_detail,
            state_dir=ctx.state_dir,
            run=ctx.run,
            platform=ctx.platform,
            err=ctx.err,
            target_id=tid,
            environ=ctx.environ,
        )


def run_targets_tick(
    config: PrimerConfig,
    state: PrimerState,
    selected_targets: tuple[str, ...],
    ctx: TickContext,
) -> bool:
    """Run one tick across *selected_targets*; return True if any target's ping failed."""
    state = count_after_gap(state, ctx.now, config.poll_minutes, selected_targets)
    pinged = _pinged_targets(config, selected_targets, ctx.now)
    shown = [tid for tid in selected_targets if config.targets[tid].show_usage]
    snapshot = _read_shared_agy(config, pinged, shown, ctx)
    results = _ping_targets(config, state, pinged, snapshot, ctx)
    latest_snapshot = snapshot
    for res in results.values():
        if res.confirmed_snapshot is not None:
            assert latest_snapshot is not None
            latest_snapshot = replace(
                res.confirmed_snapshot,
                buckets={**latest_snapshot.buckets, **res.confirmed_snapshot.buckets},
                third_party_name=(
                    res.confirmed_snapshot.third_party_name
                    or latest_snapshot.third_party_name
                ),
            )
    usage = _shared_usage(state, shown, latest_snapshot, ctx)
    recorded = PrimerState(targets=_merged_targets(state, results, usage))
    persisted = False
    persist_error = False
    if usage or any(res.changed for res in results.values()):
        persist_error = _persist(config, recorded, results, ctx) or persist_error
        persisted = True
    # After the record: a notification that hangs or fails never costs state/logs.
    _notify_results(state, recorded.targets, results, ctx)

    # Last: runs a whole CLI, so record any ping above first to avoid double-pinging.
    claude = _claude_usage(config, recorded, shown, ctx)
    if claude:
        merged = PrimerState(_merged_targets(recorded, {}, claude))
        persist_error = _persist(config, merged, {}, ctx) or persist_error
        persisted = True
    if not persisted:
        try:
            tray_view.write_tray_json(
                ctx.state_dir,
                config,
                state,
                now=ctx.now,
                agent_enabled=ctx.agent_enabled,
            )
        except OSError as exc:
            print(f"ERROR: could not write tray status: {exc}", file=ctx.err)
            persist_error = True
    return persist_error or any(res.failed for res in results.values())
