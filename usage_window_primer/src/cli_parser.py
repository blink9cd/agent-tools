"""Argument-parser option registration for ``usage_window_primer.py``.

Extracted so the primary CLI entry point stays well below the repository file-length cap
while keeping ``build_parser`` beside ``usage_window_primer.md``.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from cli_modes import (
    DEFAULT_POLL_MINUTES,
    DOCTOR_FORMATS,
    MODES,
    DefaultInt,
    DefaultStr,
)
from state_dir_guard import DefaultStateDir
from state_store import DEFAULT_PROMPT, TARGET_IDS


def add_cli_arguments(parser: argparse.ArgumentParser, default_dir: Path) -> None:
    """Register every named CLI option on *parser*."""
    parser.add_argument("--mode", required=True, choices=MODES, help="What to do.")
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=DefaultStateDir(default_dir),
        help="Directory holding config.json, state.json, and the log.",
    )
    parser.add_argument(
        "--enable",
        action="append",
        choices=TARGET_IDS,
        default=None,
        help="install only: target to enable; repeatable, claude when omitted.",
    )
    parser.add_argument(
        "--target",
        action="append",
        choices=TARGET_IDS,
        default=None,
        help="tick / set-target / set-config: target ID (repeatable for tick; once otherwise).",
    )
    parser.add_argument(
        "--state",
        choices=("on", "off"),
        default=None,
        help="set-target / set-config: send --target pings (on) or not (off).",
    )
    parser.add_argument(
        "--show-usage",
        choices=("on", "off"),
        default=None,
        help="set-target / set-config: read and show --target usage, pinged or not.",
    )
    parser.add_argument(
        "--start",
        default=None,
        help="install / set-config: no ping before this ISO 8601 moment (local if naive; "
        "'clear' in set-config removes it).",
    )
    parser.add_argument(
        "--last-run",
        default=None,
        help="install only: ISO 8601 moment a ping already happened; window end "
        "becomes it plus 5 hours until a real ping reports the true end.",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="install / set-target / set-config: model override; omitted uses each target's "
        "built-in model.",
    )
    parser.add_argument(
        "--prompt",
        default=DefaultStr(DEFAULT_PROMPT),
        help="install / set-config: the text the ping sends.",
    )
    parser.add_argument(
        "--weekly-floor",
        type=float,
        default=None,
        help="install / set-target / set-config: skip priming when weekly quota remaining is "
        "at or below this fraction in [0.0, 1.0).",
    )
    parser.add_argument(
        "--poll-minutes",
        type=int,
        default=DefaultInt(DEFAULT_POLL_MINUTES),
        help="install / set-config: minutes between ticks; must divide 60.",
    )
    parser.add_argument(
        "--ping-output-file",
        type=Path,
        default=None,
        help="tick only: classify this recorded ping output instead of running claude "
        "(hand verification; see samples/); needs an explicit --state-dir.",
    )
    parser.add_argument(
        "--report-skip",
        action="store_true",
        help="tick only: exit 3 when another tick is running, instead of with the "
        "verdict of the last recorded one.",
    )
    parser.add_argument(
        "--format",
        choices=DOCTOR_FORMATS,
        default=DefaultStr("table"),
        help="doctor only: output format (table or json).",
    )
    parser.add_argument(
        "--config-json",
        default=None,
        help="set-config only: JSON object of settings to validate and apply atomically.",
    )
    parser.add_argument(
        "--agent-enabled",
        choices=("on", "off"),
        default=None,
        help="render-status only: override whether the scheduler agent is shown as on or off.",
    )
    parser.add_argument(
        "--retry-usage",
        action="store_true",
        help="tick only: bypass the 15-minute Claude usage read throttle after a failed or timed-out read.",
    )
