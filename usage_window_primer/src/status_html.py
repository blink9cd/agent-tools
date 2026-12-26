"""Read-only, script-free HTML status page for `usage_window_primer`.

Why this exists
---------------
Both the CLI and the macOS menu-bar tray need a self-contained status page showing every
configured target's 5-hour usage window, weekly quota (for Antigravity targets), recent
pings, and active configuration. Rendering it here on top of ``status_page_kit``
keeps the page cross-platform, standard-library only, script-free, and pinned by a single
CSP style hash.

Entry point assumptions
-----------------------
Import-only: called from ``usage_window_primer.py`` (during ``install``, ``set-target``,
``tick``, and ``--mode render-status``). ``status_page_kit`` sits directly under the
repository root.

Pings and usage
---------------
A target whose usage is shown lists the limits its last usage read found in place of the
weekly quota, and has a card whether or not it is pinged.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Final

# status_page_kit, at one fixed place: its folder directly under the repository root,
# two levels above this file's own folder.
sys.path.append(str(Path(__file__).resolve().parents[2] / "status_page_kit"))

import status_page_kit as kit  # noqa: E402 - import follows the sys.path bootstrap above
from atomic_io import read_bytes_nofollow  # noqa: E402 - same bootstrap
from state_store import (  # noqa: E402 - same bootstrap
    EMPTY_TARGET_STATE,
    LOG_FILE_MAX_BYTES,
    LOG_FILENAME,
    TARGET_IDS,
    PrimerConfig,
    PrimerState,
)
from slow_rule import has_ping_trouble  # noqa: E402 - same bootstrap
from status_html_cards import (  # noqa: E402 - same bootstrap
    TargetSummary,
    classify_target,
    config_panel,
    log_rows,
    summarize_overall,
    target_grid,
)
from status_view import ParsedLogLine, parse_log_line  # noqa: E402 - same bootstrap
from target_names import display_names  # noqa: E402 - same bootstrap
import tray_view  # noqa: E402 - same bootstrap

#: File name written inside the state directory.
STATUS_HTML_FILENAME: Final = "status.html"
#: Maximum ping-log rows rendered in the Ping Log tab.
MAX_LOG_ROWS: Final = 50
#: Recent-pings preview row count on the Overview tab.
PREVIEW_LOG_ROWS: Final = 10
_PAGE_TITLE: Final = "Usage Window Primer"
_TAB_KEYS: Final = ("overview", "log", "config")
_LOG_HEADERS: Final = ("Time (UTC)", "Target", "Outcome", "Detail")

#: Monochrome primer mark, the same geometry as the tray's PrimerMark: a 300-degree arc of
#: radius 9 from 12 o'clock clockwise round to 10 o'clock, so the 60-degree opening sits in
#: the upper left, around a 4-point spark whose sides curve in toward the center.
_A1_MARK: Final = (
    '<svg class="mark" viewBox="0 0 24 24" fill="none" aria-hidden="true">'
    '<path d="M12 3 A9 9 0 1 1 4.206 7.5" stroke="currentColor" '
    'stroke-width="2.2" stroke-linecap="round"/>'
    '<path d="M12 6.6 Q12 12 17.4 12 Q12 12 12 17.4 Q12 12 6.6 12 Q12 12 12 6.6 Z" '
    'fill="currentColor"/>'
    "</svg>"
)

_GRID_CSS: Final = """\
.target-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(16rem, 1fr));
  gap: 1rem; margin-bottom: 1.25rem; }
.target-card.off { opacity: 0.72; }
.target-head { display: flex; align-items: center; justify-content: space-between;
  gap: 0.5rem; margin-bottom: 0.6rem; }
.target-name { font-size: 1rem; font-weight: 650; }
.target-off-note { margin: 0.25rem 0 0; color: var(--muted); font-size: 0.875rem; }
.progress { margin: 0.5rem 0 0.75rem; }
.progress-meta { display: flex; justify-content: space-between; font-size: 0.8125rem;
  color: var(--muted); margin-bottom: 0.25rem; gap: 0.5rem; }
.kv { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 0.35rem 1rem;
  margin: 0; font-size: 0.875rem; }
.kv dt { color: var(--muted); }
.kv dd { margin: 0; text-align: right; overflow-wrap: anywhere; }
"""

_STYLE: Final = (
    kit.THEME
    + kit.SHELL
    + kit.TABS
    + kit.CARDS
    + _GRID_CSS
    + kit.TABLES
    + kit.EXTRAS
    + kit.tab_rules(_TAB_KEYS)
    + kit.NARROW
)


def _overview_panel(
    config: PrimerConfig | None,
    state: PrimerState,
    per_target: Sequence[tuple[str, bool, TargetSummary]],
    entries: Sequence[ParsedLogLine],
    names: Mapping[str, str],
    *,
    now: datetime,
    agent_enabled: bool | None,
) -> str:
    """Render the Overview tab panel: target grid + newest 10 Recent Pings."""
    grid = target_grid(config, state, per_target, now=now, agent_enabled=agent_enabled)
    preview_heading = kit.el("h3", "Recent Pings")
    if entries:
        preview = kit.table(
            _LOG_HEADERS,
            log_rows(entries[:PREVIEW_LOG_ROWS], names),
            frozenset(),
        )
    else:
        preview = kit.empty("No pings recorded yet.")
    return (
        f'<section class="panel" id="p-overview">{kit.el("h2", "Overview")}'
        f"{grid}{preview_heading}{preview}</section>"
    )


def _log_panel(
    entries: Sequence[ParsedLogLine], total_lines: int, names: Mapping[str, str]
) -> str:
    """Render the Ping Log tab panel, capped at `MAX_LOG_ROWS`."""
    heading = kit.el("h2", "Ping Log")
    if not entries:
        body = kit.empty("No pings recorded yet.")
    else:
        capped = entries[:MAX_LOG_ROWS]
        body = kit.table(_LOG_HEADERS, log_rows(capped, names), frozenset())
        if total_lines > MAX_LOG_ROWS:
            body += kit.el(
                "p",
                kit.esc(f"Showing newest {MAX_LOG_ROWS} of {total_lines} log entries."),
                "capped",
            )
    return f'<section class="panel" id="p-log">{heading}{body}</section>'


def _sidebar_health(
    per_target: Sequence[tuple[str, bool, TargetSummary]],
    state_dir_label: str,
    names: Mapping[str, str],
) -> str:
    """Render the sidebar health list with one row per target."""
    items = "".join(
        kit.el(
            "li",
            kit.el(
                "div",
                kit.el("span", "", "dot")
                + kit.el("span", kit.esc(names[target_id]), "hname")
                + kit.el("span", kit.esc(summary.chip_label), "state"),
                "hhead",
            ),
            summary.health_class,
        )
        for target_id, _enabled, summary in per_target
    )
    state_note = kit.el("span", kit.esc(state_dir_label), "hline")
    return kit.el("ul", items, "health") + state_note


def render_status_html(
    config: PrimerConfig | None,
    state: PrimerState,
    log_lines: Sequence[str],
    *,
    now: datetime,
    state_dir_label: str,
    agent_enabled: bool | None = None,
) -> str:
    """Render the complete read-only `status.html` document."""
    per_target: list[tuple[str, bool, TargetSummary]] = []
    for target_id in TARGET_IDS:
        tcfg = config.targets.get(target_id) if config is not None else None
        enabled = True if tcfg is None else tcfg.enabled
        tstate = state.targets.get(target_id, EMPTY_TARGET_STATE)
        summary = classify_target(
            tstate,
            enabled=enabled,
            show_usage=tcfg is not None and tcfg.show_usage,
            now=now,
            agent_enabled=agent_enabled,
        )
        per_target.append((target_id, enabled, summary))

    names = display_names(state)
    any_usage = config is not None and any(
        tcfg.show_usage for tcfg in config.targets.values()
    )
    overall = summarize_overall(
        per_target, any_usage=any_usage, agent_enabled=agent_enabled
    )
    non_empty = [line.strip() for line in log_lines if line.strip()]
    entries = [parse_log_line(line) for line in reversed(non_empty)]

    top = kit.el(
        "header",
        kit.el("h1", _A1_MARK + kit.esc(_PAGE_TITLE))
        + kit.el("p", kit.esc(overall.headline), "built")
        + kit.el("p", f"Updated {kit.esc(kit.or_dash(kit.utc_text(now)))}", "age"),
        "top",
    )

    overview_tone: kit.BadgeTone = (
        "attention" if overall.chip_class in ("st warn", "st bad") else "none"
    )
    any_log_attention = agent_enabled is not False and any(
        enabled and has_ping_trouble(state.targets.get(tid, EMPTY_TARGET_STATE), now)
        for tid, enabled, _summary in per_target
    )
    log_tone: kit.BadgeTone = "attention" if any_log_attention else "none"
    tabs = kit.el(
        "div",
        kit.tab_label("overview", "Overview", overall.chip_label, tone=overview_tone)
        + kit.tab_label("log", "Ping Log", str(len(non_empty)), tone=log_tone)
        + kit.tab_label(
            "config", "Config", "1" if config is not None else "0", tone="none"
        ),
        "tabs",
    )
    sidebar = (
        '<nav class="side" aria-label="Status sections">'
        + kit.el("h2", "Status")
        + _sidebar_health(per_target, state_dir_label, names)
        + kit.el("h2", "Sections")
        + tabs
        + "</nav>"
    )
    panels = (
        _overview_panel(
            config,
            state,
            per_target,
            entries,
            names,
            now=now,
            agent_enabled=agent_enabled,
        )
        + _log_panel(entries, len(non_empty), names)
        + config_panel(config, state_dir_label, names)
    )
    shell = kit.el(
        "div",
        kit.tab_input("overview", checked=True)
        + kit.tab_input("log")
        + kit.tab_input("config")
        + sidebar
        + kit.el("main", panels),
        "shell",
    )
    return kit.head(_PAGE_TITLE, _STYLE) + kit.el("body", top + shell) + "\n</html>\n"


def _state_dir_label(state_dir: Path) -> str:
    """Home-relative display label for *state_dir*, or its leaf name outside home."""
    resolved = state_dir.resolve()
    try:
        relative = resolved.relative_to(Path.home().resolve())
    except ValueError:
        return resolved.name or str(resolved)
    if relative == Path("."):
        return "~"
    return f"~/{relative.as_posix()}"


def write_status_html(
    state_dir: Path,
    config: PrimerConfig | None,
    state: PrimerState,
    *,
    now: datetime,
    agent_enabled: bool | None = None,
) -> Path:
    """Render and atomically write ``status.html`` in *state_dir* at mode ``0600``."""
    log_path = state_dir / LOG_FILENAME
    try:
        raw = read_bytes_nofollow(log_path, max_bytes=LOG_FILE_MAX_BYTES).data
        log_lines = raw.decode("utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        log_lines = []
    html_text = render_status_html(
        config,
        state,
        log_lines,
        now=now,
        state_dir_label=_state_dir_label(state_dir),
        agent_enabled=agent_enabled,
    )
    kit.replace_private(state_dir, STATUS_HTML_FILENAME, html_text)
    tray_view.write_tray_json(
        state_dir, config, state, now=now, agent_enabled=agent_enabled
    )
    return state_dir / STATUS_HTML_FILENAME
