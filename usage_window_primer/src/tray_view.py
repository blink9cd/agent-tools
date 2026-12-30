"""Format-1 ``tray.json`` document builder and atomic writer for ``usage_window_primer``.

Builds the shared Windows tray contract payload from the primer's configuration and
per-target state, reusing ``status_html_cards.classify_target`` so the tray light and the
HTML status page always agree.

Entry point assumptions: import-only, called from ``status_html.write_status_html`` and
``tick_runner.run_targets_tick``. ``status_page_kit`` lives directly under the repository
root.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Final

# status_page_kit, at one fixed place: its folder directly under the repository root,
# two levels above this file's own folder.
sys.path.append(str(Path(__file__).resolve().parents[2] / "status_page_kit"))

import status_page_kit as kit  # noqa: E402 - import follows the sys.path bootstrap above
from state_store import (  # noqa: E402 - same bootstrap
    EMPTY_TARGET_STATE,
    PrimerConfig,
    PrimerState,
    TargetState,
    to_utc_iso,
)
from status_html_cards import (  # noqa: E402 - same bootstrap
    TargetSummary,
    classify_target,
)
from target_names import display_name  # noqa: E402 - same bootstrap

#: File name written inside the state directory for the shared tray contract.
TRAY_JSON_FILENAME: Final = "tray.json"
#: Contract format integer for ``tray.json``.
TRAY_FORMAT: Final = 1
_PERCENT_SCALE: Final = 100
_CHIP_SEVERITY: Final[dict[str, str]] = {
    "st bad": "failed",
    "st warn": "attention",
}


def _format_healthy_target(
    target_label: str,
    tstate: TargetState,
    summary: TargetSummary,
    *,
    now: datetime,
) -> str:
    """Format one healthy target's live quota and window status for an ``info`` row."""
    limits = tstate.usage.limits if tstate.usage is not None else ()
    if limits:
        body = ", ".join(
            f"{limit.label} {round(limit.remaining * _PERCENT_SCALE)}%"
            for limit in limits
        )
    else:
        body = summary.headline
    if tstate.window_ends_at is not None and now < tstate.window_ends_at:
        local_end = tstate.window_ends_at.astimezone().strftime("%H:%M")
        return f"{target_label}: {body} (resets {local_end})"
    return f"{target_label}: {body}"


def build_tray_document(
    config: PrimerConfig | None,
    state: PrimerState,
    *,
    now: datetime,
    agent_enabled: bool | None = None,
) -> dict[str, object]:
    """Build the format-1 ``tray.json`` payload for *config* and *state* at *now*."""
    attention: list[dict[str, str]] = []
    if agent_enabled is False:
        attention.append({"severity": "info", "text": "Primer agent is switched off."})
    if config is None:
        attention.append({"severity": "unknown", "text": "Config file is missing."})
    elif agent_enabled is not False:
        for target_id, tcfg in config.targets.items():
            if not (tcfg.enabled or tcfg.show_usage):
                continue
            tstate = state.targets.get(target_id, EMPTY_TARGET_STATE)
            summary = classify_target(
                tstate,
                enabled=tcfg.enabled,
                show_usage=tcfg.show_usage,
                now=now,
                agent_enabled=agent_enabled,
            )
            target_label = display_name(target_id, tstate)
            severity = _CHIP_SEVERITY.get(summary.chip_class)
            if severity is not None:
                attention.append(
                    {
                        "severity": severity,
                        "text": f"{target_label}: {summary.headline}",
                    }
                )
            else:
                attention.append(
                    {
                        "severity": "info",
                        "text": _format_healthy_target(
                            target_label, tstate, summary, now=now
                        ),
                    }
                )
    return {
        "format": TRAY_FORMAT,
        "built": to_utc_iso(now),
        "attention": attention,
    }


def write_tray_json(
    state_dir: Path,
    config: PrimerConfig | None,
    state: PrimerState,
    *,
    now: datetime,
    agent_enabled: bool | None = None,
) -> Path:
    """Serialize and atomically write ``tray.json`` in *state_dir* at mode ``0600``."""
    doc = build_tray_document(config, state, now=now, agent_enabled=agent_enabled)
    text = json.dumps(doc, indent=2, sort_keys=False) + "\n"
    kit.replace_private(state_dir, TRAY_JSON_FILENAME, text)
    return state_dir / TRAY_JSON_FILENAME
