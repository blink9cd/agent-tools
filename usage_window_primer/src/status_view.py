"""Log-line formatting/parsing and human-readable ``--mode status`` output.

Pure functions of the recorded multi-target config and state, the moment, and the
scheduler's own answer, so every row and log line is tested without a clock, a file, or
a scheduler.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ping_output import OUTCOME_FAILED, OUTCOME_SIGNED_OUT, OUTCOME_TIMED_OUT
from slow_rule import is_slow_overdue, is_streak
from state_store import (
    EMPTY_TARGET_STATE,
    TARGET_IDS,
    PrimerConfig,
    PrimerState,
    TargetState,
    to_utc_iso,
)
from target_names import display_name
from usage_view import usage_rows
from window_rules import OUTCOME_WEEKLY_GUARDED, next_ping_due

# The longest detail one log line carries. A failed result's error message arrives from the
# CLI's stream uncapped, and the log must stay one bounded line per ping attempt.
LOG_DETAIL_MAX_CHARS = 300
_TARGET_ID_SET = frozenset(TARGET_IDS)
_WINDOW_ENDS_PREFIX = "window_ends_at="
_LABEL_GAP = 2
_PERCENT_SCALE = 100


@dataclass(frozen=True)
class ParsedLogLine:
    """One parsed line from ``usage_window_primer.log``."""

    when: str
    target_id: str
    outcome: str
    window_ends_at: str | None
    detail: str


def format_log_line(
    at: datetime,
    target_id: str,
    outcome: str,
    window_ends_at: datetime | None,
    detail: str,
) -> str:
    """One log line: when, which target, which outcome, the window end, and why.

    Every character that is not printable becomes a space, and the detail's whitespace
    then collapses to single spaces. The collapsed detail is cut to
    `LOG_DETAIL_MAX_CHARS`, so the line stays bounded whatever the CLI sent.
    """
    ends = to_utc_iso(window_ends_at) or "none"
    printable = "".join(c if c.isprintable() else " " for c in detail)
    collapsed = " ".join(printable.split())[:LOG_DETAIL_MAX_CHARS]
    prefix = f"{to_utc_iso(at)} {target_id} {outcome} {_WINDOW_ENDS_PREFIX}{ends}"
    return f"{prefix} {collapsed}" if collapsed else prefix


def _split_window_and_detail(tokens: list[str]) -> tuple[str | None, str]:
    """Extract ``(window_ends_at, detail)`` from the tail tokens after *outcome*."""
    if not tokens:
        return None, ""
    if tokens[0].startswith(_WINDOW_ENDS_PREFIX):
        raw_end = tokens[0].removeprefix(_WINDOW_ENDS_PREFIX)
        window_ends_at = None if raw_end in ("", "none") else raw_end
        return window_ends_at, tokens[1] if len(tokens) > 1 else ""
    return None, " ".join(tokens)


def parse_log_line(line: str) -> ParsedLogLine:
    """Parse one log line without ever raising.

    Accepts both v2 lines (``<utc_iso> <target_id> <outcome> window_ends_at=... <detail>``)
    and legacy v1 single-target lines without ``<target_id>``, attributing legacy lines to
    ``"claude"``.
    """
    stripped = line.strip()
    parts = stripped.split(None, 2)
    if len(parts) < 2:
        return ParsedLogLine(
            when="",
            target_id="claude",
            outcome="error",
            window_ends_at=None,
            detail=stripped,
        )
    when, second = parts[0], parts[1]
    remainder = parts[2] if len(parts) == 3 else ""
    if second in _TARGET_ID_SET:
        target_id = second
        rest = remainder.split(None, 2)
        if not rest:
            return ParsedLogLine(
                when=when,
                target_id=target_id,
                outcome="error",
                window_ends_at=None,
                detail="",
            )
        outcome = rest[0]
        window_ends_at, detail = _split_window_and_detail(rest[1:])
        return ParsedLogLine(
            when=when,
            target_id=target_id,
            outcome=outcome,
            window_ends_at=window_ends_at,
            detail=detail,
        )
    tail = remainder.split(None, 1) if remainder else []
    window_ends_at, detail = _split_window_and_detail(tail)
    return ParsedLogLine(
        when=when,
        target_id="claude",
        outcome=second,
        window_ends_at=window_ends_at,
        detail=detail,
    )


def format_local(moment: datetime) -> str:
    """*moment* in this machine's local time, to the minute."""
    return moment.astimezone().isoformat(timespec="minutes")


def _local_or(moment: datetime | None, missing: str) -> str:
    """*moment* in local time, or *missing* when there is none."""
    if moment is None:
        return missing
    return format_local(moment)


def _attempt_text(state: TargetState) -> str:
    """When the last ping attempt happened, as status prints it.

    A state.json written before last_attempt_at existed recorded only successful pings, so its
    last_ping_at is the last attempt exactly when the last outcome was not a failure.
    """
    if state.last_attempt_at is not None:
        return format_local(state.last_attempt_at)
    if state.last_outcome is None:
        return "never"
    if state.last_outcome in (OUTCOME_FAILED, OUTCOME_SIGNED_OUT, OUTCOME_TIMED_OUT):
        return "unknown"
    return _local_or(state.last_ping_at, "never")


def _next_due_text(due: datetime | None, now: datetime) -> str:
    """When the next ping is due, as status prints it."""
    if due is None or due <= now:
        return "at the next tick"
    return format_local(due)


def _health_text(state: TargetState, now: datetime) -> str:
    """Whether the target's pings are getting through, as status prints it."""
    if state.last_outcome == OUTCOME_SIGNED_OUT:
        since = _local_or(state.signed_out_since, "unknown")
        return f"paused (signed out since {since})"
    if is_streak(state):
        return f"failing ({state.consecutive_failures} pings in a row)"
    guarded = state.last_outcome == OUTCOME_WEEKLY_GUARDED
    parts = ["guarded (weekly floor reached)"] if guarded else []
    if is_slow_overdue(state, now):
        since = _local_or(state.slow_since, "unknown")
        parts.append(f"slow (no answer since {since})")
    return ", ".join(parts) or "ok"


def _quota_rows(state: TargetState) -> list[tuple[str, str]]:
    """The quota the ping itself last saw, for a target whose usage is not shown."""
    rows: list[tuple[str, str]] = []
    if state.five_hour_remaining is not None:
        rows.append(
            ("5h remaining", f"{round(state.five_hour_remaining * _PERCENT_SCALE)}%")
        )
    if state.weekly_remaining is not None:
        weekly_text = f"{round(state.weekly_remaining * _PERCENT_SCALE)}%"
        if state.weekly_resets_at is not None:
            weekly_text = (
                f"{weekly_text} (resets {format_local(state.weekly_resets_at)})"
            )
        rows.append(("weekly remaining", weekly_text))
    return rows


def _target_rows(
    state: TargetState,
    *,
    enabled: bool,
    show_usage: bool,
    start: datetime | None,
    now: datetime,
) -> list[tuple[str, str]]:
    """The (label, value) rows for one target."""
    if not enabled and not show_usage:
        return [("status", "disabled")]
    usage = usage_rows(state.usage, now=now, show_moment=format_local)
    if not enabled:
        return [("pings", "off"), *usage]
    due = next_ping_due(start, state.window_ends_at)
    window_ends = _local_or(state.window_ends_at, "unknown")
    rows: list[tuple[str, str]] = [
        ("last attempt", f"{_attempt_text(state)} ({state.last_outcome or 'none'})"),
        ("last success", _local_or(state.last_ping_at, "never")),
        ("window ends", f"{window_ends} ({state.window_end_source or 'none'})"),
        ("next ping due", _next_due_text(due, now)),
    ]
    rows.extend(usage if show_usage else _quota_rows(state))
    rows.append(("consecutive failures", str(state.consecutive_failures)))
    rows.append(("health", _health_text(state, now)))
    return rows


def _format_aligned_rows(rows: list[tuple[str, str]], indent: str = "") -> list[str]:
    """Format *(label, value)* pairs into aligned text lines."""
    width = max(len(label) for label, _value in rows) + _LABEL_GAP
    return [f"{indent}{label:<{width}}{value}" for label, value in rows]


def format_status(
    config: PrimerConfig | None,
    state: PrimerState,
    *,
    now: datetime,
    state_dir: Path,
    job: tuple[str, str] | None = None,
) -> str:
    """Render the full multi-target status report for ``--mode status``."""
    global_rows: list[tuple[str, str]] = [("state dir", str(state_dir))]
    if config is None:
        global_rows.append(("start", "not installed"))
    else:
        global_rows.append(("start", _local_or(config.start, "not set")))
        global_rows.append(("poll interval", f"{config.poll_minutes} min"))
    if job is not None:
        global_rows.append((f"scheduler ({job[0]})", job[1]))
    lines = _format_aligned_rows(global_rows)
    start = config.start if config is not None else None
    for target_id in TARGET_IDS:
        tcfg = config.targets.get(target_id) if config is not None else None
        enabled = True if tcfg is None else tcfg.enabled
        show_usage = tcfg is not None and tcfg.show_usage
        tstate = state.targets.get(target_id, EMPTY_TARGET_STATE)
        lines.append("")
        lines.append(f"[{display_name(target_id, tstate)}]")
        lines.extend(
            _format_aligned_rows(
                _target_rows(
                    tstate,
                    enabled=enabled,
                    show_usage=show_usage,
                    start=start,
                    now=now,
                ),
                indent="  ",
            )
        )
    return "\n".join(lines) + "\n"
