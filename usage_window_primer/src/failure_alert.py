"""Tell the person at this machine when a usage window primer target keeps failing, and when it recovers.

A tick that fails exits 1 and logs one line, but nothing reads the agent's log, state
or exit code: a failure streak from an expired login once ran for days unnoticed. This
module decides when a per-target streak deserves a notification and delegates delivery
to `desktop_notify.notify_app`, naming the affected target (`display_name`).

The threshold is `ALERT_AFTER_FAILURES`: at the default 5-minute poll that is an hour
of failed ticks while the machine is awake, long enough that a brief outage clears without a
notification, short enough that a lasting fault such as an expired login is reported
within the hour. The counter a tick keeps only ever rises by one or starts over, so a
streak crosses the threshold exactly once and clears exactly once: one notification
each, never one per tick.

On macOS `desktop_notify.notify_app` hands off alerts to `Usage Window Primer.app` via
`app-notifications.json`, `alert-notice.json`, and `usage-window-primer://alert` (staying
silent when permission is not granted, with no AppleScript fallback). On Windows it passes
the text through environment variables to a constant PowerShell toast script, and every
other platform reports unsupported without running anything.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TextIO

# desktop_notify, at one fixed place: its folder directly under the repository root,
# as process_run places bounded_run, and for the same reason.
sys.path.append(str(Path(__file__).resolve().parents[2] / "desktop_notify"))

import desktop_notify
from ping_output import (
    OUTCOME_LIMITED,
    OUTCOME_OK,
    OUTCOME_SIGNED_OUT,
    OUTCOME_TIMED_OUT,
)
from process_run import Runner
from state_store import EMPTY_TARGET_STATE, TargetState
from target_names import display_name
from window_rules import OUTCOME_WEEKLY_GUARDED

ALERT_AFTER_FAILURES = 12  # an hour of 5-minute ticks while awake
#: Custom URL scheme handled by `Usage Window Primer.app` for native macOS alerts.
ALERT_SCHEME: Final = "usage-window-primer"
# A notification is a glance, not a record: usage_window_primer.log carries the longer detail.
_MESSAGE_MAX_CHARS = 200
_DEFAULT_SIGN_IN_HINT = "Sign in to resume."


@dataclass(frozen=True)
class Alert:
    """One notification: its title and its one-line message."""

    title: str
    message: str


#: Callback that delivers one `Alert` (used by `maybe_alert` for injectable dispatch).
Notifier = Callable[[Alert], object]


def alert_for(
    before: int,
    after: int,
    detail: str,
    *,
    target_id: str = "claude",
    label: str | None = None,
) -> Alert | None:
    """The notification a tick owes, given the failure count *before* and *after* it.

    *detail* is the tick's outcome detail, quoted in a failing alert with every
    character that is not printable (NUL and the other control characters, newlines,
    tabs, a lone surrogate) turned into a space, and then its whitespace collapsed to
    single spaces. The detail is the CLI's own text: a NUL or a lone surrogate in argv
    makes a child process fail to start at all, the CLI's error message can span lines,
    and a message cut to its cap must not spend it on blank ones. *label* names the
    target; without one its built-in name is used.
    """
    label = label or display_name(target_id, EMPTY_TARGET_STATE)
    if before < ALERT_AFTER_FAILURES <= after:
        printable = "".join(c if c.isprintable() else " " for c in detail)
        latest = " ".join(printable.split())
        title = f"{label} usage window primer is failing"
        # True of a failure and a timeout alike: a slow ping may have been sent.
        message = f"{label}: no ping has got through in {after} tries. Latest: {latest}"
        return Alert(title, message[:_MESSAGE_MAX_CHARS])
    if before >= ALERT_AFTER_FAILURES and after == 0:
        title = f"{label} usage window primer recovered"
        message = f"{label}: a ping got through after {before} tries that did not."
        return Alert(title, message)
    return None


def _quiet_end_alert(before: TargetState, label: str) -> Alert | None:
    """The notification owed when an open window, not a ping, ended *before*'s trouble."""
    if before.last_outcome == OUTCOME_SIGNED_OUT:
        return Alert(
            f"{label} usage window primer resumed",
            f"Usage window primer resumed: {label} is signed in and its window is open.",
        )
    if not is_failing(before.consecutive_failures):
        return None
    return Alert(
        f"{label} usage window primer recovered",
        f"{label}: its window is open, so no ping is due. The last "
        f"{before.consecutive_failures} tries got none through.",
    )


def _check_answered_alert(
    before: TargetState, after: TargetState, label: str
) -> Alert | None:
    """The notification owed when a check ended *before*'s trouble but the ping did not get through.

    A sign-in is confirmed when a slow ping is recorded as ``timed_out``: a check that was
    slow itself would have kept ``signed_out``. The pause was announced, so its end is too,
    here, since no later tick will know of it. The same goes for a weekly pause whose reads
    had been slow for long enough to be announced.
    """
    if (
        before.last_outcome == OUTCOME_SIGNED_OUT
        and after.last_outcome == OUTCOME_TIMED_OUT
    ):
        return Alert(
            f"{label} usage window primer resumed",
            f"Usage window primer resumed: {label} is signed in, but its first ping is "
            "slow. It will be tried again.",
        )
    started_over = 0 < after.consecutive_failures < before.consecutive_failures
    # Tries counted during a sign-out are left out: they were never announced.
    announced = before.last_outcome == OUTCOME_WEEKLY_GUARDED and is_failing(
        before.consecutive_failures
    )
    if announced and started_over:
        return Alert(
            f"{label} usage window primer recovered",
            f"{label}: its quota can be read again after {before.consecutive_failures} "
            "tries. The ping after that has not got through yet.",
        )
    return None


def alert_for_transition(
    before: TargetState,
    after: TargetState,
    detail: str,
    *,
    target_id: str = "claude",
) -> Alert | None:
    """The notification a tick owes for transitioning *target_id* from *before* to *after*.

    Entering ``signed_out`` fires one pause notification (even when transitioning
    directly from a failure streak, so no bogus recovery alert fires); staying
    ``signed_out`` is silent; recovering from ``signed_out`` to ``ok`` or ``limited``
    fires one resume notification, and so does a confirmed sign-in whose first ping is only
    slow. Trouble that ended without a ping is worded so, and a
    weekly pause ends it silently. Every other transition delegates to `alert_for`.
    """
    label = display_name(target_id, after)
    was_signed_out = before.last_outcome == OUTCOME_SIGNED_OUT
    now_signed_out = after.last_outcome == OUTCOME_SIGNED_OUT
    if not was_signed_out and now_signed_out:
        return Alert(
            f"{label} usage window primer paused",
            f"Usage window primer paused: {label} is signed out. {_DEFAULT_SIGN_IN_HINT}",
        )
    if was_signed_out and now_signed_out:
        return None
    good = after.last_outcome in (OUTCOME_OK, OUTCOME_LIMITED)
    if after.consecutive_failures == 0 and before.last_ping_at == after.last_ping_at:
        return _quiet_end_alert(before, label) if good else None
    if was_signed_out and good:
        return Alert(
            f"{label} usage window primer resumed",
            f"Usage window primer resumed: {label} is signed in and a ping got through.",
        )
    answered = _check_answered_alert(before, after, label)
    if answered is not None:
        return answered
    return alert_for(
        # Tries counted during a sign-out were never announced: the pause was.
        0 if was_signed_out else before.consecutive_failures,
        after.consecutive_failures,
        detail,
        target_id=target_id,
        label=label,
    )


def maybe_alert(
    before: TargetState,
    after: TargetState,
    *,
    target_id: str,
    notifier: Notifier,
    detail: str = "",
) -> Alert | None:
    """Compute any alert owed by *before* -> *after* for *target_id* and pass it to *notifier*."""
    alert = alert_for_transition(before, after, detail, target_id=target_id)
    if alert is not None:
        notifier(alert)
    return alert


def notify_transition(
    before: TargetState,
    after: TargetState,
    detail: str,
    *,
    state_dir: Path,
    run: Runner,
    platform: str,
    err: TextIO,
    target_id: str = "claude",
    environ: Mapping[str, str] | None = None,
) -> None:
    """Send any alert owed by *before* -> *after*, reporting a refused one to *err*.

    Never changes the caller's exit code: a machine with no notification route must
    still keep its window.
    """
    alert = alert_for_transition(before, after, detail, target_id=target_id)
    if alert is None:
        return
    problem = send_alert(
        run, alert, state_dir=state_dir, platform=platform, environ=environ
    )
    if problem is not None:
        print(f"WARNING: could not show the alert notification: {problem}", file=err)


def is_failing(consecutive_failures: int) -> bool:
    """Whether *consecutive_failures* is a streak: the count the alert fires at, or more."""
    return consecutive_failures >= ALERT_AFTER_FAILURES


def send_alert(
    run: Runner,
    alert: Alert,
    *,
    state_dir: Path,
    platform: str = sys.platform,
    environ: Mapping[str, str] | None = None,
) -> str | None:
    """Show *alert* through `desktop_notify.notify_app`; None when accepted or skipped.

    Never raises for a failed run: *run* reports a missing launcher as exit 127 and a
    hung one as a timeout exit, and the caller only reports the problem. On macOS,
    notifications are handed off to `Usage Window Primer.app` via *state_dir* and
    `ALERT_SCHEME` when `app-notifications.json` allows them, and stay silent otherwise.
    On an unsupported platform nothing is run and the answer names the platform.
    """
    last_code: int | None = None
    last_err = ""

    def _run_cmd(argv: Sequence[str], timeout: float, env: Mapping[str, str]) -> int:
        nonlocal last_code, last_err
        code, _out, err = run(list(argv), timeout, dict(env), None)
        last_code = code
        last_err = err
        return code

    result = desktop_notify.notify_app(
        alert.title,
        alert.message,
        state=state_dir,
        scheme=ALERT_SCHEME,
        platform=platform,
        run=_run_cmd,
        environ=os.environ if environ is None else environ,
    )
    if result in (
        desktop_notify.NotifyResult.SHOWN,
        desktop_notify.NotifyResult.SKIPPED,
    ):
        return None
    if result is desktop_notify.NotifyResult.UNSUPPORTED:
        return f"alert notifications are not supported on {platform}"
    if last_code is not None:
        return f"exit {last_code}: {' '.join(last_err.split())}"
    return "could not write alert notice"
