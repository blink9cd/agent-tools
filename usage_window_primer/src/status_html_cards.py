"""Card, badge, and table helpers for the multi-target `status_html` page.

Pure functions returning escaped HTML fragments built on `status_page_kit`, with zero inline
styles and zero scripts.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final

# status_page_kit, at one fixed place: its folder directly under the repository root,
# two levels above this file's own folder.
sys.path.append(str(Path(__file__).resolve().parents[2] / "status_page_kit"))

import status_page_kit as kit  # noqa: E402 - import follows the sys.path bootstrap above
from failure_alert import is_failing  # noqa: E402 - same bootstrap
from state_store import (  # noqa: E402 - same bootstrap
    EMPTY_TARGET_STATE,
    TARGET_DISPLAY_NAMES,
    TARGET_IDS,
    PrimerConfig,
    PrimerState,
    TargetState,
)
from status_view import ParsedLogLine  # noqa: E402 - same bootstrap
from window_rules import (  # noqa: E402 - same bootstrap
    OUTCOME_WEEKLY_GUARDED,
    WINDOW_LENGTH,
    next_ping_due,
)

_PERCENT_SCALE: Final = 100


@dataclass(frozen=True)
class TargetSummary:
    """Visual classification for one target or the overall primer rollup."""

    headline: str
    chip_label: str
    chip_class: str
    health_class: str
    bar_class: str
    severity: int


def classify_target(
    state: TargetState,
    *,
    enabled: bool,
    now: datetime,
    agent_enabled: bool | None,
) -> TargetSummary:
    """Classify one target's state into a chip, sidebar tone, and severity rank."""
    if agent_enabled is False:
        return TargetSummary(
            "Primer agent is switched off", "Off", "st off", "h", "bar", 0
        )
    if not enabled:
        return TargetSummary("Target disabled", "Off", "st off", "h", "bar", 0)
    if state.last_outcome == "signed_out":
        return TargetSummary(
            "Paused (signed out)", "Paused", "st warn", "h warn", "bar warn", 4
        )
    if state.last_outcome == OUTCOME_WEEKLY_GUARDED:
        return TargetSummary(
            "Weekly quota floor reached", "Guarded", "st warn", "h warn", "bar warn", 3
        )
    if is_failing(state.consecutive_failures):
        return TargetSummary(
            "Primer is failing", "Failing", "st bad", "h bad", "bar warn", 5
        )
    if state.consecutive_failures > 0:
        return TargetSummary(
            "Transient ping failures", "Degraded", "st warn", "h warn", "bar warn", 3
        )
    if state.window_ends_at is not None and now < state.window_ends_at:
        return TargetSummary("Usage window is open", "Open", "st", "h ok", "bar", 2)
    return TargetSummary(
        "Waiting for next poll slot", "Waiting", "st", "h ok", "bar", 1
    )


def summarize_overall(
    per_target: Sequence[tuple[str, bool, TargetSummary]],
    *,
    agent_enabled: bool | None,
) -> TargetSummary:
    """Roll per-target summaries up into the header headline and Overview tab badge."""
    if agent_enabled is False:
        return TargetSummary(
            "Primer agent is switched off", "Off", "st off", "h", "bar", 0
        )
    enabled_summaries = [summary for _tid, enabled, summary in per_target if enabled]
    if not enabled_summaries:
        return TargetSummary("All targets disabled", "Off", "st off", "h", "bar", 0)
    return max(enabled_summaries, key=lambda item: item.severity)


def outcome_pill(raw_outcome: str) -> tuple[str, str]:
    """Map a log outcome token to its pill text and CSS class."""
    if raw_outcome in ("ok", "limited"):
        return raw_outcome, "st"
    if raw_outcome in ("signed_out", OUTCOME_WEEKLY_GUARDED):
        return raw_outcome, "st warn"
    if raw_outcome in ("failed", "error"):
        return "error", "st bad"
    return raw_outcome, "st off"


def log_rows(entries: Sequence[ParsedLogLine]) -> list[str]:
    """Render parsed log lines as HTML table rows with a `Target` column."""
    rows: list[str] = []
    for entry in entries:
        label, cls = outcome_pill(entry.outcome)
        target_label = TARGET_DISPLAY_NAMES.get(entry.target_id, entry.target_id)
        when_text = kit.or_dash(entry.when or None)
        rows.append(
            kit.el(
                "tr",
                kit.cell(when_text, "mono")
                + kit.cell(target_label)
                + kit.el("td", kit.el("span", kit.esc(label), cls))
                + kit.cell(entry.detail),
            )
        )
    return rows


def _progress_block(state: TargetState, now: datetime, bar_class: str) -> str:
    """Render the 5-hour window progress bar using inline SVG (zero inline styles)."""
    if state.window_ends_at is not None and now < state.window_ends_at:
        remaining = (state.window_ends_at - now).total_seconds()
        total = WINDOW_LENGTH.total_seconds()
        elapsed_ratio = max(0.0, min(1.0, (total - remaining) / total))
        pct = round(elapsed_ratio * _PERCENT_SCALE)
        left_text = f"{kit.age(remaining)} remaining"
        right_text = f"Ends {kit.or_dash(kit.utc_text(state.window_ends_at))}"
    elif state.window_ends_at is not None:
        pct = 0
        left_text = "Window ended"
        right_text = kit.or_dash(kit.utc_text(state.window_ends_at))
    else:
        pct = 0
        left_text = "No active window"
        right_text = kit.or_dash(None)

    meta = kit.el(
        "div",
        kit.el("span", kit.esc(left_text))
        + kit.el("span", kit.esc(right_text), "mono"),
        "progress-meta",
    )
    svg = (
        f'<svg class="{kit.esc(bar_class)}" viewBox="0 0 100 6" '
        'preserveAspectRatio="none" aria-hidden="true">'
        f'<rect x="0" y="0" width="{pct}" height="6" rx="3"/></svg>'
    )
    return kit.el("div", meta + svg, "progress")


def _pct_or_dash(value: float | None) -> str:
    """Format a 0.0..1.0 remaining fraction as a percentage, or an em-dash."""
    if value is None:
        return kit.or_dash(None)
    return f"{round(value * _PERCENT_SCALE)}%"


def target_card(
    target_id: str,
    state: TargetState,
    summary: TargetSummary,
    *,
    enabled: bool,
    start: datetime | None,
    now: datetime,
    agent_enabled: bool | None,
) -> str:
    """Render one target card for the Overview target grid."""
    name = TARGET_DISPLAY_NAMES[target_id]
    head = kit.el(
        "div",
        kit.el("span", kit.esc(name), "target-name")
        + kit.el("span", kit.esc(summary.chip_label), summary.chip_class),
        "target-head",
    )
    if agent_enabled is False or not enabled:
        note = "Agent switched off" if agent_enabled is False else "Disabled"
        return kit.el(
            "div",
            head + kit.el("p", kit.esc(note), "target-off-note"),
            "card target-card off",
        )

    progress = _progress_block(state, now, summary.bar_class)
    due = next_ping_due(start, state.window_ends_at)
    if due is None or due <= now:
        next_text = "at next tick"
    else:
        next_text = (
            f"{kit.or_dash(kit.utc_text(due))} ({kit.age((due - now).total_seconds())})"
        )
    last_text = (
        kit.ago((now - state.last_ping_at).total_seconds())
        if state.last_ping_at is not None
        else "never"
    )
    rows: list[tuple[str, str]] = [
        ("Next ping", next_text),
        ("Last ping", last_text),
    ]
    if target_id.startswith("agy_"):
        rows.extend(
            (
                ("5h remaining", _pct_or_dash(state.five_hour_remaining)),
                ("Weekly remaining", _pct_or_dash(state.weekly_remaining)),
                ("Weekly reset", kit.or_dash(kit.utc_text(state.weekly_resets_at))),
            )
        )
    rows.append(("Failures", str(state.consecutive_failures)))
    items = "".join(
        kit.el("dt", kit.esc(label)) + kit.el("dd", kit.esc(value), "mono")
        for label, value in rows
    )
    return kit.el(
        "div",
        head + progress + kit.el("dl", items, "kv"),
        "card target-card",
    )


def target_grid(
    config: PrimerConfig | None,
    state: PrimerState,
    per_target: Sequence[tuple[str, bool, TargetSummary]],
    *,
    now: datetime,
    agent_enabled: bool | None,
) -> str:
    """Render the responsive grid of per-target cards."""
    start = config.start if config is not None else None
    cards = "".join(
        target_card(
            target_id,
            state.targets.get(target_id, EMPTY_TARGET_STATE),
            summary,
            enabled=enabled,
            start=start,
            now=now,
            agent_enabled=agent_enabled,
        )
        for target_id, enabled, summary in per_target
    )
    return kit.el("div", cards, "target-grid")


def config_panel(config: PrimerConfig | None, state_dir_label: str) -> str:
    """Render the Config tab panel with global settings and per-target table."""
    heading = kit.el("h2", "Config")
    if config is None:
        body = kit.empty("No configuration recorded yet. Run --mode install first.")
        return f'<section class="panel" id="p-config">{heading}{body}</section>'

    global_pairs = (
        ("poll_minutes", str(config.poll_minutes)),
        ("start", kit.or_dash(kit.utc_text(config.start))),
        ("state_dir", state_dir_label),
    )
    global_rows = [
        kit.el("tr", kit.cell(key, "mono") + kit.cell(val, "mono"))
        for key, val in global_pairs
    ]
    global_table = kit.table(("Setting", "Value"), global_rows, frozenset())

    target_rows: list[str] = []
    for target_id in TARGET_IDS:
        tcfg = config.targets[target_id]
        enabled_pill = kit.el(
            "span", "yes" if tcfg.enabled else "no", "st" if tcfg.enabled else "st off"
        )
        floor_text = f"{round(tcfg.weekly_floor * _PERCENT_SCALE)}%"
        target_rows.append(
            kit.el(
                "tr",
                kit.cell(TARGET_DISPLAY_NAMES[target_id])
                + kit.el("td", enabled_pill)
                + kit.cell(tcfg.model, "mono")
                + kit.cell(floor_text, "mono")
                + kit.cell(kit.or_dash(tcfg.binary_path), "mono"),
            )
        )
    targets_heading = kit.el("h3", "Targets")
    targets_table = kit.table(
        ("Target", "Enabled", "Model", "Weekly floor", "Binary"),
        target_rows,
        frozenset(),
    )
    return (
        f'<section class="panel" id="p-config">{heading}{global_table}'
        f"{targets_heading}{targets_table}</section>"
    )
