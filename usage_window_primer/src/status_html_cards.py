"""Card, badge, and table helpers for the multi-target `status_html` page.

Pure functions returning escaped HTML fragments built on `status_page_kit`, with zero inline
styles and zero scripts.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final

# status_page_kit, at one fixed place: its folder directly under the repository root,
# two levels above this file's own folder.
sys.path.append(str(Path(__file__).resolve().parents[2] / "status_page_kit"))

import status_page_kit as kit  # noqa: E402 - import follows the sys.path bootstrap above
from slow_rule import (  # noqa: E402 - same bootstrap
    has_ping_trouble,
    is_read_overdue,
    is_slow_overdue,
    is_streak,
)
from state_store import (  # noqa: E402 - same bootstrap
    EMPTY_TARGET_STATE,
    TARGET_IDS,
    PrimerConfig,
    PrimerState,
    TargetState,
)
from status_view import ParsedLogLine  # noqa: E402 - same bootstrap
from target_names import display_name  # noqa: E402 - same bootstrap
from usage_record import (  # noqa: E402 - same bootstrap
    STATUS_OK,
    STATUS_SIGNED_OUT,
    STATUS_TIMED_OUT,
)
from usage_view import usage_rows  # noqa: E402 - same bootstrap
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


def _classify_usage_only(state: TargetState, now: datetime) -> TargetSummary:
    """Classify a target whose usage is shown but which is never pinged.

    Severity stays 0 whatever the read said: only pings can turn the page's headline.
    """
    usage = state.usage
    slow = usage is not None and usage.status == STATUS_TIMED_OUT
    if (
        usage is None
        or usage.status == STATUS_OK
        or (slow and not is_read_overdue(usage, now))
    ):
        return TargetSummary("Showing usage", "Usage only", "st", "h ok", "bar", 0)
    chip = "Signed out" if usage.status == STATUS_SIGNED_OUT else "Read failed"
    if slow:
        chip = "Slow"
    return TargetSummary(chip, chip, "st warn", "h warn", "bar", 0)


def classify_target(
    state: TargetState,
    *,
    enabled: bool,
    show_usage: bool,
    now: datetime,
    agent_enabled: bool | None,
) -> TargetSummary:
    """Classify one target's state into a chip, sidebar tone, and severity rank."""
    if agent_enabled is False:
        return TargetSummary(
            "Primer agent is switched off", "Off", "st off", "h", "bar", 0
        )
    if not enabled and show_usage:
        return _classify_usage_only(state, now)
    if not enabled:
        return TargetSummary("Target disabled", "Off", "st off", "h", "bar", 0)
    if state.last_outcome == "signed_out":
        return TargetSummary(
            "Paused (signed out)", "Paused", "st warn", "h warn", "bar warn", 4
        )
    if is_streak(state):
        return TargetSummary(
            "Primer is failing", "Failing", "st bad", "h bad", "bar warn", 5
        )
    slow = is_slow_overdue(state, now)
    if state.last_outcome == OUTCOME_WEEKLY_GUARDED:
        headline, chip = "Weekly quota floor reached", "Guarded"
        if slow:
            headline, chip = f"{headline}, slow to answer", f"{chip}, slow"
        return TargetSummary(headline, chip, "st warn", "h warn", "bar warn", 3)
    if slow:
        return TargetSummary(
            "Slow to answer", "Slow", "st warn", "h warn", "bar warn", 3
        )
    if has_ping_trouble(state, now):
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
    any_usage: bool,
    agent_enabled: bool | None,
) -> TargetSummary:
    """Roll per-target summaries up into the header headline and Overview tab badge."""
    if agent_enabled is False:
        return TargetSummary(
            "Primer agent is switched off", "Off", "st off", "h", "bar", 0
        )
    enabled_summaries = [summary for _tid, enabled, summary in per_target if enabled]
    if not enabled_summaries and any_usage:
        return TargetSummary(
            "Showing usage; pings are off", "Usage only", "st", "h ok", "bar", 0
        )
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


def log_rows(entries: Sequence[ParsedLogLine], names: Mapping[str, str]) -> list[str]:
    """Render parsed log lines as HTML table rows, each target under its name in *names*."""
    rows: list[str] = []
    for entry in entries:
        label, cls = outcome_pill(entry.outcome)
        target_label = names[entry.target_id]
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


def _usage_card_rows(state: TargetState, now: datetime) -> list[tuple[str, str]]:
    """The usage rows of one card, with moments in UTC as the rest of the page has them."""
    return usage_rows(
        state.usage, now=now, show_moment=lambda at: kit.or_dash(kit.utc_text(at))
    )


def _kv_list(rows: Sequence[tuple[str, str]]) -> str:
    """Render (label, value) rows as one card's definition list."""
    items = "".join(
        kit.el("dt", kit.esc(label)) + kit.el("dd", kit.esc(value), "mono")
        for label, value in rows
    )
    return kit.el("dl", items, "kv")


def _ping_rows(
    state: TargetState, start: datetime | None, now: datetime
) -> list[tuple[str, str]]:
    """When the next ping is due and when the last one got through."""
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
    return [("Next ping", next_text), ("Last ping", last_text)]


def target_card(
    target_id: str,
    state: TargetState,
    summary: TargetSummary,
    *,
    enabled: bool,
    show_usage: bool,
    start: datetime | None,
    now: datetime,
    agent_enabled: bool | None,
) -> str:
    """Render one target card for the Overview target grid."""
    name = display_name(target_id, state)
    head = kit.el(
        "div",
        kit.el("span", kit.esc(name), "target-name")
        + kit.el("span", kit.esc(summary.chip_label), summary.chip_class),
        "target-head",
    )
    if agent_enabled is False or not (enabled or show_usage):
        note = "Agent switched off" if agent_enabled is False else "Disabled"
        return kit.el(
            "div",
            head + kit.el("p", kit.esc(note), "target-off-note"),
            "card target-card off",
        )

    if not enabled:
        return kit.el(
            "div", head + _kv_list(_usage_card_rows(state, now)), "card target-card"
        )

    progress = _progress_block(state, now, summary.bar_class)
    rows = _ping_rows(state, start, now)
    if show_usage:
        rows.extend(_usage_card_rows(state, now))
    elif (
        target_id.startswith("agy_")
        or state.five_hour_remaining is not None
        or state.weekly_remaining is not None
        or state.weekly_resets_at is not None
    ):
        rows.extend(
            (
                ("5h remaining", _pct_or_dash(state.five_hour_remaining)),
                ("Weekly remaining", _pct_or_dash(state.weekly_remaining)),
                ("Weekly reset", kit.or_dash(kit.utc_text(state.weekly_resets_at))),
            )
        )
    rows.append(("Failures", str(state.consecutive_failures)))
    return kit.el("div", head + progress + _kv_list(rows), "card target-card")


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
            show_usage=config is not None and config.targets[target_id].show_usage,
            start=start,
            now=now,
            agent_enabled=agent_enabled,
        )
        for target_id, enabled, summary in per_target
    )
    return kit.el("div", cards, "target-grid")


def _switch_cell(is_on: bool) -> str:
    """One yes or no table cell for a per-target setting."""
    pill = kit.el("span", "yes" if is_on else "no", "st" if is_on else "st off")
    return kit.el("td", pill)


def config_panel(
    config: PrimerConfig | None, state_dir_label: str, names: Mapping[str, str]
) -> str:
    """Render the Config tab panel with global settings and per-target table."""
    heading = kit.el("h2", "Config")
    if config is None:
        body = kit.empty(
            "No configuration recorded yet. Open Primer Settings in the menu-bar app "
            "and choose Reset Settings or Install."
        )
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
        floor_text = f"{round(tcfg.weekly_floor * _PERCENT_SCALE)}%"
        target_rows.append(
            kit.el(
                "tr",
                kit.cell(names[target_id])
                + _switch_cell(tcfg.enabled)
                + _switch_cell(tcfg.show_usage)
                + kit.cell(tcfg.model, "mono")
                + kit.cell(floor_text, "mono")
                + kit.cell(kit.or_dash(tcfg.binary_path), "mono"),
            )
        )
    targets_heading = kit.el("h3", "Targets")
    targets_table = kit.table(
        ("Target", "Send pings", "Show usage", "Model", "Weekly floor", "Binary"),
        target_rows,
        frozenset(),
    )
    return (
        f'<section class="panel" id="p-config">{heading}{global_table}'
        f"{targets_heading}{targets_table}</section>"
    )
