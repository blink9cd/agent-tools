"""`install`, `uninstall`, and the settings document for the primer menu-bar tray.

Installs one launchd agent (`local.usage-window-primer.menubar`) through
`mk_agent.install_app`, running the signed bundle executable directly. Refuses before any
write: a linked git worktree, a non-absolute Python interpreter path, or a checkout
missing the sibling `usage_window_primer/usage_window_primer.py`. Writes format-1
`settings.json` atomically at mode 0600.

Entry point assumptions: imported after `uwp_libs.install` has placed `menubar_kit` and
`signed_app` on `sys.path`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

import signed_app  # noqa: F401 - puts signed_app's src/ and its libraries on sys.path

import mk_agent
import mk_layout
import uwp_bundle
import uwp_layout
from app_host import Host
from app_install import refuse_linked_worktree
from mk_bundle import Refused

#: The settings document's format number.
SETTINGS_FORMAT: Final = 1
#: The settings key naming `usage_window_primer.py`, which status also checks.
PRIMER_SCRIPT_KEY: Final = "primer_script"
#: The primer script's relative location under the parent `agent_tools` folder.
PRIMER_SCRIPT_PARTS: Final = ("usage_window_primer", "usage_window_primer.py")
#: Files inside the primer state directory that the app opens.
STATUS_HTML_NAME: Final = "status.html"
LOG_FILE_NAME: Final = "usage_window_primer.log"
#: Added to any error raised after the old app was stopped.
STOPPED_NOTE: Final = "the usage window primer tray is stopped until the next login or a re-run of install"


def primer_script_path(script: Path) -> Path:
    """Return `usage_window_primer.py` in the checkout holding the entry `script`."""
    return script.parents[1].joinpath(*PRIMER_SCRIPT_PARTS)


def settings_document(
    layout: mk_layout.Layout, home: Path, python: str, script: Path
) -> dict[str, object]:
    """Build the format-1 settings document for an install of `script` under `python`."""
    state = uwp_layout.state_dir(layout, home)
    return {
        "format": SETTINGS_FORMAT,
        "python": python,
        "menubar": str(script),
        PRIMER_SCRIPT_KEY: str(primer_script_path(script)),
        "state_dir": str(state),
        "status_html": str(state / STATUS_HTML_NAME),
        "log_file": str(state / LOG_FILE_NAME),
        "primer_label": uwp_layout.primer_label(layout),
    }


def document_bytes(document: dict[str, object]) -> bytes:
    """Serialize a settings document as sorted, indented UTF-8 JSON with a newline."""
    return (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")


def install(
    host: Host, layout: mk_layout.Layout, python: str
) -> int:  # pragma: only-on posix
    """Install the app, settings, and agent; return 0 once confirmed running."""
    refuse_linked_worktree(host)
    if not Path(python).is_absolute():
        raise Refused(
            f"the interpreter {python} is not an absolute path; run install with one"
        )
    script = host.script.resolve()
    primer = primer_script_path(script)
    if not primer.is_file():
        raise Refused(
            f"{primer} is missing: install from a checkout that holds "
            "usage_window_primer"
        )
    document = settings_document(layout, host.home, python, script)
    install_plan = mk_agent.AppInstall(
        settings=document_bytes(document),
        environment={},
        stopped_note=STOPPED_NOTE,
        bundle=uwp_bundle.OPTIONS,
    )
    return mk_agent.install_app(
        host, layout, uwp_bundle.package_dir(host), install_plan
    )


def uninstall(host: Host, layout: mk_layout.Layout) -> None:
    """Unload the tray agent and remove its plist; keep the app and its settings."""
    mk_agent.uninstall_app(host, layout)
