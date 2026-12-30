"""`status`: health report for the usage window primer tray, as text or JSON.

`gather_status` composes the kit's checks in the kit's prescribed order: the tray's own
switch first (a tray switched off on purpose returns the `off` report ahead of every
other check), then a missing LaunchAgent plist returns "not installed" (cannot judge),
then `check_agent`, `check_app` (including legacy-bundle detection), and the tray's own
settings check (`settings.json` readable and naming an existing `usage_window_primer.py`).

Entry point assumptions: imported after `uwp_libs.install` has placed `menubar_kit` and
`signed_app` on `sys.path`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

import app_location
import atomic_write
import mk_layout
import mk_status
import uwp_install
from app_host import Host

#: The tool's name in a report.
TOOL: Final = "usage window primer tray"
#: The single row an off report carries.
OFF_ROW: Final = ("agent", "switched off")
#: Upper bound on settings.json read size (64 KiB).
_SETTINGS_MAX_BYTES: Final = 64 * 1024

Checked = tuple[list[mk_status.Row], list[mk_status.Reason]]


def _attention(text: str) -> mk_status.Reason:
    """Build a needs-attention reason."""
    return mk_status.Reason(mk_status.NEEDS_ATTENTION, text)


def _read_settings(settings_file: Path) -> dict[str, object] | None:
    """Read the settings document safely via nofollow, or None if invalid/refused."""
    try:
        raw = atomic_write.read_bytes_nofollow(
            settings_file, max_bytes=_SETTINGS_MAX_BYTES
        ).data.decode("utf-8")
        document = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return None
    return document if isinstance(document, dict) else None


def check_settings(settings_file: Path) -> Checked:
    """Check that `settings_file` is readable and names an existing primer script."""
    document = _read_settings(settings_file)
    if document is None:
        return [("settings", "unreadable")], [
            _attention(f"the settings file is missing or unreadable: {settings_file}")
        ]
    primer = document.get(uwp_install.PRIMER_SCRIPT_KEY)
    if (
        not isinstance(primer, str)
        or not Path(primer).is_absolute()
        or not Path(primer).is_file()
    ):
        return [("settings", "readable"), ("primer_script", "missing")], [
            _attention(
                "the settings name no usage_window_primer.py that exists, so Ping Now "
                "cannot run; run install again"
            )
        ]
    return [("settings", "readable"), ("primer_script", "present")], []


def gather_status(host: Host, layout: mk_layout.Layout) -> mk_status.StatusReport:
    """Run all tray health checks and return the combined `StatusReport`."""
    label = layout.launchd_label
    is_off, rows, reasons = mk_status.check_switch(host, label)
    if is_off:
        return mk_status.off_report(TOOL, (OFF_ROW,))
    paths = layout.paths(host.home)
    if not paths.launch_agent_plist.exists():
        cannot = mk_status.Reason(
            mk_status.CANNOT_JUDGE, "the app agent is not installed"
        )
        return mk_status.StatusReport(
            TOOL, (*rows, ("agent", "not installed")), (*reasons, cannot)
        )
    legacy = (
        (
            paths.legacy_bundle,
            layout.bundle_id,
            app_location.agent_plists(paths.launch_agents_dir),
        )
        if paths.legacy_bundle != paths.app_bundle
        else None
    )
    for found_rows, found_reasons in (
        mk_status.check_agent(host, label, switch=reasons),
        mk_status.check_app(host, paths.app_bundle, legacy=legacy),
        check_settings(paths.settings_file),
    ):
        rows += found_rows
        reasons += found_reasons
    return mk_status.StatusReport(TOOL, tuple(rows), tuple(reasons))
