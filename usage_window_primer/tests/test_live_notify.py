"""One real notification through `Usage Window Primer.app`: the boundary no fake can prove.

The unit suites prove what the alert says and that `desktop_notify.notify_app` writes
`alert-notice.json` and launches `/usr/bin/open -g usage-window-primer://alert`, but not
that macOS delivers the banner through `Usage Window Primer.app`. Opt-in with
``USAGE_WINDOW_PRIMER_LIVE_NOTIFY=1`` because it puts a notification on screen, which
someone must be watching to confirm; it is skipped, not failed, without that variable or
without `/usr/bin/open` on PATH.
"""

from __future__ import annotations

import os
import shutil
import sys
import unittest
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT / "src"))

from failure_alert import Alert, send_alert  # noqa: E402 - import follows the sys.path bootstrap above
import app_handoff  # noqa: E402 - failure_alert's bootstrap put it on sys.path
from process_run import run_process  # noqa: E402 - same bootstrap
from scheduler import default_state_dir  # noqa: E402 - same bootstrap

LIVE = os.environ.get("USAGE_WINDOW_PRIMER_LIVE_NOTIFY") == "1"
HAS_OPEN = shutil.which(app_handoff.OPEN) is not None


@unittest.skipUnless(
    LIVE and HAS_OPEN,
    "set USAGE_WINDOW_PRIMER_LIVE_NOTIFY=1 with /usr/bin/open on PATH",
)
class LiveNotifyTest(unittest.TestCase):
    """A real notification is accepted; the person watching confirms it appeared."""

    def test_a_real_notification_is_accepted(self) -> None:
        alert = Alert("Claude usage window primer (test)", "Live notification test")
        state_dir = default_state_dir(Path.home(), os.environ, sys.platform)
        self.assertIsNone(send_alert(run_process, alert, state_dir=state_dir))


if __name__ == "__main__":
    unittest.main()
