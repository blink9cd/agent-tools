#!/usr/bin/env python3
"""Hand off macOS notifications to an agent's own `.app` bundle via a state directory.

Why this exists
---------------
Background agents on macOS cannot post native `UNUserNotificationCenter` banners from a
bare script, and falling back to `/usr/bin/osascript` attributes alerts to Script Editor
or bypasses per-app notification permission. Instead, each agent ships a small `.app`
bundle that records whether the user granted notification permission in
`app-notifications.json` and registers a custom `<scheme>://alert` URL handler.

How handoff works
-----------------
`handoff` checks `app-notifications.json` with a no-follow, size-bounded read. When
notifications are not explicitly allowed (`{"allowed": true}`), it returns
`NotifyResult.SKIPPED` without writing a notice or launching any process — never falling
back to `osascript`. When allowed, it writes `alert-notice.json` atomically with mode
`0o600` and launches `/usr/bin/open -g <scheme>://alert` with an allowlisted macOS
environment. `notify_app` selects `handoff` on darwin, `desktop_notify.notify` on win32,
and `NotifyResult.UNSUPPORTED` elsewhere.

Entry point assumptions: imported as a library beside `desktop_notify.py` (or via
`desktop_notify`'s re-exports) under Python 3.11+.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Final

# Resolve sibling libraries relative to this file's location.
_HERE = Path(__file__).resolve().parent
sys.path.append(str(_HERE))
sys.path.append(str(_HERE.parent / "atomic_write"))

import atomic_write  # noqa: E402 - import follows the sys.path bootstrap above

#: Permission flag written by the companion `.app` bundle inside the state directory.
NOTIFICATIONS_FILE: Final = "app-notifications.json"
#: Notice payload written atomically before invoking `<scheme>://alert`.
ALERT_NOTICE_FILE: Final = "alert-notice.json"
#: Upper bound on `app-notifications.json` bytes read by `app_notifications_allowed`.
MAX_NOTIFICATIONS_BYTES: Final = 1024
#: Restrictive file mode for `alert-notice.json` (owner read/write only).
NOTICE_FILE_MODE: Final = 0o600

#: macOS LaunchServices launcher and background flag (do not steal focus).
OPEN: Final = "/usr/bin/open"
OPEN_BACKGROUND: Final = "-g"
#: Default timeout in seconds for `/usr/bin/open -g`.
OPEN_TIMEOUT_S: Final = 10.0

#: Maximum length of a custom URL scheme accepted by `alert_url`.
MAX_SCHEME_CHARS: Final = 72
#: Strict ASCII scheme pattern: starts with a letter, then letters, digits, or hyphens.
SCHEME_PATTERN: Final = re.compile(
    rf"\A[A-Za-z][A-Za-z0-9-]{{0,{MAX_SCHEME_CHARS - 1}}}\Z"
)

_EXIT_OK: Final = 0


def alert_url(scheme: str) -> str:
    """Validate `scheme` against `SCHEME_PATTERN` and return `<scheme>://alert`.

    Raises `ValueError` when `scheme` is empty, over `MAX_SCHEME_CHARS` characters, or
    contains disallowed characters.
    """
    if SCHEME_PATTERN.match(scheme) is None:
        raise ValueError(f"invalid URL scheme: {scheme!r}")
    return f"{scheme}://alert"


def app_notifications_allowed(state: Path) -> bool:
    """Return True iff `state / NOTIFICATIONS_FILE` is a regular JSON dict with `allowed: true`.

    Reads with `atomic_write.read_bytes_nofollow` bounded by `MAX_NOTIFICATIONS_BYTES`.
    Any missing, oversized, symlinked, malformed, or non-dict file answers False.
    """
    try:
        raw = atomic_write.read_bytes_nofollow(
            state / NOTIFICATIONS_FILE, max_bytes=MAX_NOTIFICATIONS_BYTES
        )
        document = json.loads(raw.data.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return False
    return isinstance(document, dict) and document.get("allowed") is True


def handoff(
    state: Path,
    scheme: str,
    title: str,
    message: str,
    *,
    run: desktop_notify.RunCmd,
    environ: Mapping[str, str] = os.environ,
    timeout_s: float = OPEN_TIMEOUT_S,
) -> desktop_notify.NotifyResult:
    """Hand off one alert to `<scheme>://alert` when `app-notifications.json` allows it.

    Validates `scheme` first (raising `ValueError` on invalid input), sanitizes `title`
    and `message`, returns `NotifyResult.SKIPPED` when notifications are not allowed, and
    otherwise writes `alert-notice.json` atomically before launching `/usr/bin/open -g`.
    """
    url = alert_url(scheme)
    safe_title = desktop_notify.safe_text(title, desktop_notify.TITLE_LIMIT)
    safe_message = desktop_notify.safe_text(message, desktop_notify.BODY_LIMIT)
    if not app_notifications_allowed(state):
        return desktop_notify.NotifyResult.SKIPPED
    payload = (
        json.dumps(
            {"id": uuid.uuid4().hex, "title": safe_title, "message": safe_message}
        ).encode("utf-8")
        + b"\n"
    )
    try:
        atomic_write.replace_bytes(
            state / ALERT_NOTICE_FILE, payload, mode=NOTICE_FILE_MODE
        )
    except OSError:
        return desktop_notify.NotifyResult.FAILED
    argv = [OPEN, OPEN_BACKGROUND, url]
    env = desktop_notify.allowlisted_darwin_env(environ)
    try:
        code = run(argv, timeout_s, env)
    except (OSError, subprocess.TimeoutExpired):
        return desktop_notify.NotifyResult.FAILED
    return (
        desktop_notify.NotifyResult.SHOWN
        if code == _EXIT_OK
        else desktop_notify.NotifyResult.FAILED
    )


def notify_app(
    title: str,
    body: str,
    *,
    state: Path,
    scheme: str,
    platform: str,
    run: desktop_notify.RunCmd,
    environ: Mapping[str, str],
    app_id: str | None = None,
) -> desktop_notify.NotifyResult:
    """Notify via app handoff on darwin, toast on win32, and `UNSUPPORTED` elsewhere.

    Validates `scheme` (and a non-None `app_id`) on every platform so typos fail
    everywhere. Never falls back to `osascript` on darwin.
    """
    alert_url(scheme)
    if app_id is not None:
        desktop_notify.validate_app_id(app_id)
    if platform == desktop_notify.DARWIN:
        return handoff(state, scheme, title, body, run=run, environ=environ)
    if platform == desktop_notify.WIN32:
        return desktop_notify.notify(
            title,
            body,
            platform=platform,
            run=run,
            environ=environ,
            app_id=app_id,
        )
    return desktop_notify.NotifyResult.UNSUPPORTED


# Imported after public definitions so `desktop_notify` can re-export them without a
# circular import regardless of which module a caller imports first.
import desktop_notify  # noqa: E402 - intentional late import to break module cycle
