"""The usage_window_primer's launchd user agent: build its plist, load and unload it, confirm both.

The schedule is ``StartCalendarInterval``, one ``{Minute: m}`` entry per poll slot,
and deliberately not ``StartInterval``: `man launchd.plist` documents that an interval
job misses firings while the machine sleeps, whereas calendar firings missed during sleep
coalesce into one firing on wake, and the catch-up ping depends on that. ``RunAtLoad``
covers a power-off, which no calendar firing survives.

Every command goes through the injected `Runner`, so no test touches the real agent
list. Loading and unloading are both confirmed by polling ``launchctl print`` rather than
trusting a command's own exit code, and a ``print`` that fails outright (a timeout, an
unrunnable launchctl) is read as no answer at all, never as "not loaded", which would
let an uninstall report success while the agent is still running.

`launcher_program` selects the agent's program (the Toolkit Launcher documentation lives in
the upstream repository, outside this export).
When this checkout holds the launcher (`uwp_launcher` finds its client) on macOS and it
answers healthy, the launcher is the program and ``--python <venv>/bin/python --script
<script> --`` lead the arguments: the team-signed launcher is what lets Login Items honor
the plist's ``AssociatedBundleIdentifiers``, which it ignores for an ad-hoc-signed
interpreter. Present but not healthy, install refuses before the plist is written; absent,
the plist keeps the direct form, ``[python, script, --mode, tick, ...]``.

`LaunchdBackend` puts these functions behind the `scheduler.SchedulerBackend` interface,
which is all the CLI calls.
"""

from __future__ import annotations

import json
import plistlib
import re
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import ModuleType

import uwp_launcher
from atomic_io import ReadRefused, read_bytes_nofollow
from process_run import Runner

# AgentError is the error every backend shares.
from scheduler import (
    MINUTES_PER_HOUR,
    AgentError,
    InstallRefused,
    InstallRequest,
    LauncherProgram,
    validate_poll_minutes,
)
from stable_program import stable_program
from state_store import write_bytes_atomic

# The key launchd looks the job up by: a literal name only because launchd requires one,
# kept in this one place.
LAUNCHD_LABEL = "local.usage-window-primer"
# Both run by their absolute macOS paths, never looked up on PATH, so no folder earlier
# on PATH can choose which launchctl loads the agent or which id names its domain.
LAUNCHCTL = "/bin/launchctl"
ID_COMMAND = "/usr/bin/id"
LAUNCHCTL_TIMEOUT_SECONDS = 30.0
# launchctl's "Could not find service" exit: the label is not loaded in the domain.
LAUNCHCTL_NOT_FOUND_EXIT = 113
# bootout of a running job can take a moment to settle, so confirmation polls.
CONFIRM_ATTEMPTS = 5
CONFIRM_INTERVAL_SECONDS = 0.5
STDOUT_FILENAME = "launchd.out.log"
STDERR_FILENAME = "launchd.err.log"
#: The tray app's layout.json, the one source of its bundle id: the sibling project
#: usage_window_primer_menubar, found beside this tool's own folder. Only the production
#: seams name it; a backend handed None names no app.
LIVE_TRAY_LAYOUT: Path = (
    Path(__file__).resolve().parents[2] / "usage_window_primer_menubar" / "layout.json"
)
# A layout is a few hundred bytes; the bound only refuses a file that is plainly not one.
TRAY_LAYOUT_MAX_BYTES = 64 * 1024
TRAY_BUNDLE_ID_KEY = "bundle_id"
#: The only platform the launcher exists on.
_DARWIN = "darwin"
#: The client's `locate` seam: (argv, timeout) -> (exit code, stdout, stderr).
LocateRun = Callable[[Sequence[str], float], tuple[int, str, str]]


def plist_path(home: Path) -> Path:
    """Where the user agent's plist lives under *home*."""
    return home / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"


def calendar_minutes(poll_minutes: int) -> list[int]:
    """The minute marks a *poll_minutes* schedule fires on.

    Raises ValueError unless *poll_minutes* divides 60 (`validate_poll_minutes`).
    """
    validate_poll_minutes(poll_minutes)
    return list(range(0, MINUTES_PER_HOUR, poll_minutes))


# Apple CFBundleIdentifier syntax: ASCII alphanumerics, dots, hyphens, underscores,
# starting with an alphanumeric (never a leading '-' or control/whitespace character).
_BUNDLE_ID_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._-]*\Z")


def read_tray_bundle_ids(layout: Path | None) -> tuple[str, ...]:
    """The tray app's bundle id from its *layout* file, as the plist's app list.

    None reads nothing and an absent file names no app (the tray is not shipped
    everywhere), so both give ``()``. A file that is present but unreadable, oversized,
    not JSON, or without a valid ``bundle_id`` raises AgentError, rather than silently
    installing an agent Login Items files under the signer's name.
    """
    if layout is None:
        return ()
    try:
        raw = read_bytes_nofollow(layout, max_bytes=TRAY_LAYOUT_MAX_BYTES).data
    except FileNotFoundError:
        return ()
    except ReadRefused as exc:
        if exc.reason == ReadRefused.REASON_TOO_LARGE:
            raise AgentError(
                f"the tray layout {layout} is larger than {TRAY_LAYOUT_MAX_BYTES} bytes"
            ) from exc
        raise AgentError(f"could not read the tray layout {layout}: {exc}") from exc
    except OSError as exc:
        raise AgentError(f"could not read the tray layout {layout}: {exc}") from exc
    return (_bundle_id_from(raw, layout),)


def _bundle_id_from(raw: bytes, layout: Path) -> str:
    """The valid ``bundle_id`` in *raw*; AgentError naming *layout* if none."""
    try:
        parsed: object = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise AgentError(f"the tray layout {layout} is not JSON: {exc}") from exc
    bundle_id = parsed.get(TRAY_BUNDLE_ID_KEY) if isinstance(parsed, dict) else None
    if not isinstance(bundle_id, str) or not _BUNDLE_ID_RE.fullmatch(bundle_id):
        raise AgentError(
            f"the tray layout {layout} has no valid string {TRAY_BUNDLE_ID_KEY!r}"
        )
    return bundle_id


def tick_arguments(state_dir: Path) -> list[str]:
    """What every firing passes the script: one tick against *state_dir*."""
    return ["--mode", "tick", "--state-dir", str(state_dir)]


def launcher_program(
    python: str,
    script: str,
    script_args: Sequence[str],
    *,
    client: ModuleType | None,
    locate: LocateRun | None = None,
    platform: str = sys.platform,
    prefix: str = sys.prefix,
    base_prefix: str = sys.base_prefix,
) -> list[str] | None:
    """The agent's launcher-form ProgramArguments, or None for the direct form.

    None off macOS and when *client* is None (no launcher client in this checkout), and
    whenever the client finds no launcher CLI. The interpreter is the virtual
    environment's ``bin/python`` (*prefix* and *base_prefix* are ``sys``'s for a real
    install), since the launcher's allowlist names that spelling; *script* is passed as
    given. *locate* replaces the client's own ``locate`` call; None leaves it the real
    one. A launcher present but not healthy raises InstallRefused with the client's text.
    """
    if platform != _DARWIN or client is None:
        return None
    interpreter = client.venv_python(python, prefix, base_prefix)
    run = {} if locate is None else {"run": locate}
    try:
        program = client.launcher_program(
            script, list(script_args), python=interpreter, platform=platform, **run
        )
    except client.LauncherRefused as error:
        raise InstallRefused(str(error)) from error
    return None if program is None else [str(word) for word in program]


def live_launcher_program(
    python: str, script: str, script_args: Sequence[str]
) -> list[str] | None:
    """`launcher_program` against this checkout's own client and the real ``locate``."""
    return launcher_program(
        python, script, script_args, client=uwp_launcher.load_client()
    )


def build_plist(
    python: str,
    script: str,
    state_dir: Path,
    poll_minutes: int,
    environment: Mapping[str, str] | None = None,
    *,
    apps: Sequence[str] = (),
    program: Sequence[str] | None = None,
) -> bytes:
    """The agent plist: one tick of *script* on every poll slot, and one at load.

    A non-empty *environment* becomes the job's ``EnvironmentVariables``; an empty or
    absent one writes no such key, so the job inherits launchd's environment unchanged.
    *apps* names the app the agent belongs to, written as ``AssociatedBundleIdentifiers``;
    empty writes no such key. Login Items honors it only when the program is signed by
    the app's team, so through the launcher, never for a bare interpreter. *program* is
    the launcher form `launcher_program` chose; None writes the direct form, whose two
    paths `stable_program` spells so a Homebrew upgrade keeps them.
    """
    direct = [*stable_program(python, script), *tick_arguments(state_dir)]
    job: dict[str, object] = {
        "Label": LAUNCHD_LABEL,
        "ProgramArguments": direct if program is None else list(program),
        "StartCalendarInterval": [
            {"Minute": minute} for minute in calendar_minutes(poll_minutes)
        ],
        "RunAtLoad": True,
        "StandardOutPath": str(state_dir / STDOUT_FILENAME),
        "StandardErrorPath": str(state_dir / STDERR_FILENAME),
    }
    if environment:
        job["EnvironmentVariables"] = dict(environment)
    if apps:
        job["AssociatedBundleIdentifiers"] = list(apps)
    return plistlib.dumps(job, sort_keys=True)


def _launchctl(run: Runner, *args: str) -> tuple[int, str, str]:
    """Run one ``launchctl`` subcommand with the standard timeout."""
    return run([LAUNCHCTL, *args], LAUNCHCTL_TIMEOUT_SECONDS, None, None)


def user_domain(run: Runner) -> str:
    """The launchd GUI domain of the invoking user, read from ``id -u``.

    Read through the runner rather than `os.getuid`, which typeshed declares only off
    Windows: the gate type-checks for win32 too, and a platform-narrowed branch there
    could never be covered.
    """
    code, out, err = run([ID_COMMAND, "-u"], LAUNCHCTL_TIMEOUT_SECONDS, None, None)
    uid = out.strip()
    if code != 0 or not uid.isdigit():
        reason = err.strip() or uid
        raise AgentError(f"could not read the user id (exit {code}): {reason}")
    return f"gui/{uid}"


def agent_loaded(run: Runner, domain: str) -> bool:
    """Whether launchd currently has the agent loaded in *domain*.

    True on exit 0 and False on `LAUNCHCTL_NOT_FOUND_EXIT`. Any other exit (a timeout,
    an unrunnable launchctl) answers neither way, so it raises AgentError carrying the
    exit code and stderr instead of passing for "not loaded".
    """
    code, _out, err = _launchctl(run, "print", f"{domain}/{LAUNCHD_LABEL}")
    if code == 0:
        return True
    if code == LAUNCHCTL_NOT_FOUND_EXIT:
        return False
    raise AgentError(f"launchctl print failed (exit {code}): {err.strip()}")


def _wait_for_loaded(
    run: Runner, domain: str, *, loaded: bool, sleep: Callable[[float], None]
) -> None:
    """Poll until the agent's loaded state equals *loaded*; raise AgentError if it never does.

    A failed read counts as "not settled yet" and polling continues, so a transient
    launchctl error is retried rather than mistaken for either state. The final error
    names the wanted state and carries the last failed read, if there was one.
    """
    last_error: AgentError | None = None
    for _attempt in range(CONFIRM_ATTEMPTS):
        try:
            if agent_loaded(run, domain) == loaded:
                return
        except AgentError as exc:
            last_error = exc
        sleep(CONFIRM_INTERVAL_SECONDS)
    wanted = "loaded" if loaded else "not loaded"
    message = f"the agent was never read as {wanted} in {CONFIRM_ATTEMPTS} attempts"
    if last_error is not None:
        message = f"{message}; last read error: {last_error}"
    raise AgentError(message)


def _bootout_confirmed(
    run: Runner, domain: str, *, sleep: Callable[[float], None]
) -> None:
    """Boot the agent out of *domain* and confirm it is gone; raise AgentError if not."""
    # The exit code is ignored on purpose: booting out an agent that was never loaded
    # fails, which is the normal first install. The read-back decides, and bootout's
    # stderr is kept only to explain a read-back that never settles.
    _code, _out, err = _launchctl(run, "bootout", f"{domain}/{LAUNCHD_LABEL}")
    try:
        _wait_for_loaded(run, domain, loaded=False, sleep=sleep)
    except AgentError as exc:
        raise AgentError(f"{exc}; launchctl bootout said: {err.strip()}") from exc


def install_agent(
    plist_file: Path,
    plist_bytes: bytes,
    run: Runner,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Write the plist, (re)load the agent, and confirm launchd has it loaded."""
    domain = user_domain(run)
    write_bytes_atomic(plist_file, plist_bytes)
    # bootout first so a reinstall replaces cleanly, and wait for the old instance to
    # finish tearing down: bootstrap over a still-loaded job fails intermittently.
    _bootout_confirmed(run, domain, sleep=sleep)
    # Re-enable before bootstrap in case the user previously disabled the agent in the tray.
    enable_code, enable_out, enable_err = _launchctl(
        run, "enable", f"{domain}/{LAUNCHD_LABEL}"
    )
    if enable_code != 0:
        reason = enable_err.strip() or enable_out.strip()
        raise AgentError(f"launchctl enable failed (exit {enable_code}): {reason}")
    code, out, err = _launchctl(run, "bootstrap", domain, str(plist_file))
    if code != 0:
        reason = err.strip() or out.strip()
        raise AgentError(f"launchctl bootstrap failed (exit {code}): {reason}")
    _wait_for_loaded(run, domain, loaded=True, sleep=sleep)


def uninstall_agent(
    plist_file: Path,
    run: Runner,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Unload the agent, confirm it is gone, then remove its plist.

    The plist is removed only after a read-back confirms the unload, so a failed or
    unsettled read-back leaves it in place for a retry.
    """
    domain = user_domain(run)
    _bootout_confirmed(run, domain, sleep=sleep)
    plist_file.unlink(missing_ok=True)


class LaunchdBackend:
    """The launchd user agent as a `scheduler.SchedulerBackend`, over the functions above."""

    label = "launchd agent"

    def __init__(
        self,
        run: Runner,
        home: Path,
        *,
        tray_layout: Path | None = None,
        launcher: LauncherProgram | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Drive launchctl through *run*; the plist lives under *home*.

        *tray_layout* is the tray app's layout.json naming its bundle id, read only at
        install. None reads nothing: only the production seams name LIVE_TRAY_LAYOUT.
        *launcher* chooses the program, asked only at install; None keeps the direct
        form, and only the production seams name the live one.
        """
        self._run = run
        self._plist_file = plist_path(home)
        self.tray_layout = tray_layout
        self.launcher = launcher
        self._sleep = sleep

    def install(self, request: InstallRequest) -> None:
        """Write the plist for *request*, load it, and confirm launchd has it.

        The plist names the tray's bundle id (`read_tray_bundle_ids`), read now and
        baked in. A malformed layout raises AgentError before anything is written, and
        a launcher present but not healthy InstallRefused.
        """
        apps = (
            () if self.tray_layout is None else read_tray_bundle_ids(self.tray_layout)
        )
        program = (
            None
            if self.launcher is None
            else self.launcher(
                request.python, request.script, tick_arguments(request.state_dir)
            )
        )
        plist = build_plist(
            request.python,
            request.script,
            request.state_dir,
            request.poll_minutes,
            apps=apps,
            program=program,
        )
        install_agent(self._plist_file, plist, self._run, sleep=self._sleep)

    def uninstall(self) -> None:
        """Unload the agent, confirm it is gone, then remove its plist."""
        uninstall_agent(self._plist_file, self._run, sleep=self._sleep)

    def describe_state(self) -> str:
        """``loaded``, ``not loaded``, or ``unknown (<error>)`` when launchd cannot be read."""
        try:
            loaded = agent_loaded(self._run, user_domain(self._run))
        except AgentError as exc:
            return f"unknown ({exc})"
        return "loaded" if loaded else "not loaded"
