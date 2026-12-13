"""`switch`, `enable`, and `disable` wrappers with exact-label primer switch safety.

`switch_primer` toggles strictly `layout.extras["primer_label"]`
(`local.usage-window-primer`) and refuses any other label with exit 2 and
`<tool>: could not switch on|off: <reason>` on stdout before touching launchd.
`switch_own` toggles the tray's own launchd agent through `menubar_kit`.

Entry point assumptions: imported after `uwp_libs.install` has placed `menubar_kit` and
`signed_app` on `sys.path`.
"""

from __future__ import annotations

from typing import Final

import mk_layout
import mk_switch
import uwp_layout
from app_host import Host

#: The command name every switch outcome line starts with, which the app displays.
SWITCH_TOOL: Final = "usage-window-primer"
#: Family prefix passed to `mk_switch.switch_agent` after exact-label validation.
_LABEL_PREFIX: Final = "local."


def switch_primer(
    host: Host,
    layout: mk_layout.Layout,
    *,
    on: bool,
    label: str | None = None,
) -> int:
    """Toggle strictly the declared primer agent on or off; 0 switched, 2 refused."""
    expected = uwp_layout.primer_label(layout)
    chosen = expected if label is None else label
    if chosen != expected:
        error = ValueError(f"{chosen} is not {expected}")
        return mk_switch.report_failure(
            host.out, host.err, tool=SWITCH_TOOL, on=on, error=error
        )
    return mk_switch.switch_agent(
        host, layout, chosen, tool=SWITCH_TOOL, prefix=_LABEL_PREFIX, on=on
    )


def switch_own(host: Host, layout: mk_layout.Layout, *, on: bool) -> int:
    """Toggle the tray's own launchd agent on or off; 0 switched, 2 could not."""
    return mk_switch.switch_own(host, layout, tool=SWITCH_TOOL, on=on)


def report_unbuilt(*, on: bool, error: BaseException) -> int:
    """Print the could-not switch line on standard streams when no host was built."""
    return mk_switch.report_unbuilt(tool=SWITCH_TOOL, on=on, error=error)
