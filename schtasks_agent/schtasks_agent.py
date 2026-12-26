r"""Install, uninstall, switch, run and end a Task Scheduler task, each confirmed by a read-back.

Why this exists
---------------
The Task Scheduler counterpart of ``launchd_agent``: every workspace job that runs under
Task Scheduler repeats one sequence, write the task XML, register it with ``schtasks``,
and wait until ``schtasks /Query`` says it is there. This module is that sequence written
once, lifted from the usage_window_primer's proven task backend. It decides nothing about
what a task runs: the caller hands it a task name, an XML path and the XML text.

Every verb is act, then confirm. The verb's exit code is kept only to explain a read-back
that fails; the read-back (the ``/Query /FO CSV /NH`` Status column, or schtasks' English
``cannot find`` wording for an absent task) is the confirmation. A reading that is neither
wanted state keeps polling until the deadline, and the last one explains the error. The
one exception is ``/Create``: when it replaces a registered task, the old registration
answers the read-back as well as the new one would, so only its own exit can say the new
XML never landed, and a ``/Create`` that fails or times out raises at once.

Switching off has a second read-back. A task switched off while it runs still lists as
Running, so a Running answer is settled by the task's ``/Query /XML`` definition.

``schtasks.exe`` is always run from ``%SYSTEMROOT%\System32``, never looked up on ``PATH``,
so no folder earlier on ``PATH`` (or the working directory, which Windows searches first)
chooses which schtasks registers the task.

Entry point assumptions
-----------------------
Import-only: no CLI and no output. Every schtasks call goes through the :class:`Schtasks`
handed in, so a test scripts Task Scheduler and never reaches it; :func:`real_schtasks` is
the one host seam. The shared libraries it imports are found by a bounded upward search
from this file, which looks for each library in its own folder and its parent.
"""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Final

#: The shared libraries this module reaches: the atomic file replacement, the bounded
#: subprocess runner, and the scheduler artifacts whose task-name rule a task must pass.
_LIBRARIES: Final = ("atomic_write", "bounded_run", "os_schedule_gen")
#: How many of the starting file's ancestors the search reads: its own folder and its
#: parent. Each library is a sibling of this module's folder in both layouts it ships in,
#: ``<repo>/utilities/<name>`` and an export's ``<root>/<name>``, so the parent finds it
#: in either, and the search never reads above an export root.
_ANCESTORS_SEARCHED: Final = 2


def _nearest_library(name: str, start: Path) -> Path | None:
    """The nearest folder above *start* holding ``<name>.py``, if any.

    Each ancestor is tried as ``<ancestor>/<name>``, and only the first
    ``_ANCESTORS_SEARCHED`` ancestors are read: its own folder and its parent.
    """
    for ancestor in list(start.parents)[:_ANCESTORS_SEARCHED]:
        folder = ancestor / name
        if (folder / f"{name}.py").is_file():
            return folder
    return None


sys.path += [
    str(folder)
    for name in _LIBRARIES
    for folder in [_nearest_library(name, Path(__file__).resolve())]
    if folder is not None
]
# The private /Query reader and folder listing live in src/, re-exported below.
sys.path.append(str(Path(__file__).resolve().parent / "src"))

import atomic_write  # noqa: E402 - import follows the sys.path bootstrap above
import os_schedule_gen  # noqa: E402, F401 - same bootstrap; importing it puts its src/ on sys.path
from bounded_run import run_bounded  # noqa: E402 - same bootstrap

# os_schedule_gen's task-path rule, the one its build_task_xml applies. It lives in that
# tool's private src/, which importing os_schedule_gen above has put on sys.path.
from sched_escape import refuse_bad_task_name  # noqa: E402 - same bootstrap
from schtasks_list import listing_argv, read_listing  # noqa: E402 - same bootstrap
from schtasks_text import reads_switched_off, reason  # noqa: E402 - same bootstrap

# Re-exported: callers import these from this module, never from its private src/.
from schtasks_list import ListedTask as ListedTask  # noqa: E402 - same bootstrap
from schtasks_text import TaskReading as TaskReading  # noqa: E402 - same bootstrap
from schtasks_text import TaskState as TaskState  # noqa: E402 - same bootstrap
from schtasks_text import read_query as read_query  # noqa: E402 - same bootstrap

#: Windows sets this in every process; schtasks.exe is found under it.
SYSTEM_ROOT_VARIABLE: Final = "SYSTEMROOT"
#: The Windows folder's default location, for a stripped environment or a non-local value.
SYSTEM_ROOT_FALLBACK: Final = "C:\\Windows"
USERDOMAIN_VARIABLE: Final = "USERDOMAIN"
USERNAME_VARIABLE: Final = "USERNAME"
#: The windowless interpreter python.org builds ship beside ``python.exe``.
PYTHONW_NAME: Final = "pythonw.exe"
#: How long one wait for Task Scheduler to settle may take before the operation fails.
DEFAULT_DEADLINE_S: Final = 30.0
#: The pause between two reads of a task's state while waiting.
POLL_S: Final = 0.5
#: The bound on any one schtasks call.
SCHTASKS_TIMEOUT_S: Final = 30.0
#: The XML file's mode: owner-only on POSIX, read-only bit clear on Windows.
_XML_MODE: Final = 0o600
#: The states that mean a task is registered, whatever its switch and activity.
REGISTERED: Final = frozenset({TaskState.READY, TaskState.RUNNING, TaskState.DISABLED})
#: The states that mean a task is switched on.
ENABLED: Final = frozenset({TaskState.READY, TaskState.RUNNING})
#: The states that mean a registered task is not running.
NOT_RUNNING: Final = frozenset({TaskState.READY, TaskState.DISABLED})
#: Runs one argv under a timeout in seconds and returns the completed process.
RunCmd = Callable[[Sequence[str], float], "subprocess.CompletedProcess[str]"]


class SchtasksError(Exception):
    """Task Scheduler did not settle in the wanted state, or schtasks could not be run."""


@dataclass(frozen=True)
class Schtasks:
    """The host facts every step uses: how to run schtasks, which one, and time."""

    #: Runs an argv under a timeout in seconds; raises ``subprocess.TimeoutExpired`` on expiry.
    run: RunCmd
    #: The absolute schtasks.exe every call runs, from :func:`schtasks_path`.
    schtasks_exe: str
    clock: Callable[[], float]
    sleep: Callable[[float], None]


#: Takes one reading of the named task.
ReadState = Callable[[Schtasks, str], TaskReading]


def _has_control_chars(text: str) -> bool:
    """True when *text* contains any C0 control character or DEL."""
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def _is_local_windows_path(raw: str) -> bool:
    """True when *raw* is an absolute local Windows drive path with no ``..`` or controls."""
    if not raw or _has_control_chars(raw):
        return False
    candidate = PureWindowsPath(raw)
    return (
        candidate.is_absolute()
        and len(candidate.drive) == len("C:")
        and candidate.drive.endswith(":")
        and ".." not in candidate.parts
    )


def schtasks_path(environ: Mapping[str, str]) -> str:
    r"""``%SYSTEMROOT%\System32\schtasks.exe`` from *environ*.

    Looks up ``SYSTEMROOT`` case-insensitively. A value that is not a clean local drive
    path falls back to the default Windows folder.
    """
    raw = ""
    for key, value in environ.items():
        if key.upper() == SYSTEM_ROOT_VARIABLE:
            raw = value
            break
    root = (
        PureWindowsPath(raw)
        if _is_local_windows_path(raw)
        else PureWindowsPath(SYSTEM_ROOT_FALLBACK)
    )
    return str(root / "System32" / "schtasks.exe")


def logon_user(environ: Mapping[str, str]) -> str:
    r"""``USERDOMAIN\USERNAME`` from *environ*; SchtasksError when unset or malformed."""
    domain = environ.get(USERDOMAIN_VARIABLE, "")
    user = environ.get(USERNAME_VARIABLE, "")
    missing = [
        name
        for name, value in ((USERDOMAIN_VARIABLE, domain), (USERNAME_VARIABLE, user))
        if not value
    ]
    if missing:
        raise SchtasksError(
            f"cannot name the logon user: {', '.join(missing)} is not set"
        )
    for name, value in ((USERDOMAIN_VARIABLE, domain), (USERNAME_VARIABLE, user)):
        if not value.strip() or "\\" in value or _has_control_chars(value):
            raise SchtasksError(
                f"invalid logon user field {name}: must not be blank or contain control chars or backslashes"
            )
    return f"{domain}\\{user}"


def pythonw_beside(python: str, is_file: Callable[[Path], bool] = Path.is_file) -> str:
    """``pythonw.exe`` next to *python*; ValueError on non-local path, SchtasksError if absent.

    The path is built as a Windows path on every host: a task only runs on Windows, and a
    POSIX path would read the backslashes as part of one file name.
    """
    if not _is_local_windows_path(python):
        raise ValueError(
            f"python interpreter path must be an absolute local Windows path: {python!r}"
        )
    candidate = str(PureWindowsPath(python).with_name(PYTHONW_NAME))
    if not is_file(Path(candidate)):
        raise SchtasksError(
            f"no {PYTHONW_NAME} beside the interpreter {python}; "
            "use a python.org build of Python, which ships it"
        )
    return candidate


def _argv(ctl: Schtasks, verb: str, task_name: str, *extra: str) -> list[str]:
    r"""One schtasks command against *task_name*, which must be a ``\Folder\Task`` path.

    Raises ValueError for any other name before anything runs: ``/TN`` reads the name as a
    folder tree, so a ``..`` or an empty segment would act on another task.
    """
    refuse_bad_task_name(task_name)
    return [ctl.schtasks_exe, verb, "/TN", task_name, *extra]


def read_task(ctl: Schtasks, task_name: str) -> TaskReading:
    """One bounded ``/Query`` of *task_name*; a timeout or unrunnable schtasks is UNKNOWN."""
    argv = _argv(ctl, "/Query", task_name, "/FO", "CSV", "/NH")
    try:
        done = ctl.run(argv, SCHTASKS_TIMEOUT_S)
    except subprocess.TimeoutExpired as error:
        # The bound that ran out: the caller's runner may set a shorter one than asked for.
        return TaskReading(TaskState.UNKNOWN, f"timed out after {error.timeout:g} s")
    except OSError as error:
        return TaskReading(TaskState.UNKNOWN, f"could not run: {error}")
    return read_query(done.returncode, done.stdout, done.stderr)


def list_tasks(ctl: Schtasks, folder: str) -> tuple[ListedTask, ...]:
    r"""Every task directly in the root folder *folder* (``LocalAgents``), sorted by name.

    A folder that does not exist lists nothing. Raises ValueError before anything runs when
    *folder* is not one plain name, and SchtasksError when the listing fails, times out or
    is not whole: a partial list would report a missing agent as never installed.
    """
    argv = listing_argv(ctl.schtasks_exe, folder)
    try:
        done = ctl.run(argv, SCHTASKS_TIMEOUT_S)
    except subprocess.TimeoutExpired as error:
        raise SchtasksError(
            f"listing {folder} timed out after {error.timeout:g} s"
        ) from error
    except OSError as error:
        raise SchtasksError(f"listing {folder} could not run: {error}") from error
    if done.returncode != 0:
        said = reason(done.stdout, done.stderr) or f"exit {done.returncode}"
        raise SchtasksError(f"listing {folder} failed: {said}")
    tasks = read_listing(done.stdout)
    if tasks is None:
        raise SchtasksError(f"listing {folder} gave an unreadable answer")
    return tasks


def definition_is_off(ctl: Schtasks, task_name: str) -> bool:
    """One bounded ``/Query /XML``: whether *task_name*'s definition is switched off.

    It tells a running task's switch, which :func:`read_task` cannot: Task Scheduler lists
    a running task as Running whatever its switch. A query that fails, times out or cannot
    run is False, never an error, so only True is an answer.
    """
    try:
        done = ctl.run(_argv(ctl, "/Query", task_name, "/XML"), SCHTASKS_TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError):
        return False
    return done.returncode == 0 and reads_switched_off(done.stdout)


def _read_switching_off(ctl: Schtasks, task_name: str) -> TaskReading:
    """``read_task``, but a running task whose definition is off reads DISABLED.

    Task Scheduler lists a running task as Running until it ends, whatever its switch.
    """
    reading = read_task(ctl, task_name)
    if reading.state is TaskState.RUNNING and definition_is_off(ctl, task_name):
        return TaskReading(TaskState.DISABLED, "")
    return reading


def _describe(reading: TaskReading) -> str:
    """A reading for an error message: its state, and why when it is unknown."""
    return (
        f"{reading.state.value} ({reading.why})" if reading.why else reading.state.value
    )


def _refuse_unwaitable(wanted: frozenset[TaskState]) -> None:
    """Raise ValueError for an empty *wanted*, or one holding UNKNOWN, which is no answer."""
    if not wanted or TaskState.UNKNOWN in wanted:
        raise ValueError(
            f"a wait needs settled states, not {sorted(s.value for s in wanted)}"
        )


def wait_for(
    ctl: Schtasks,
    task_name: str,
    wanted: frozenset[TaskState],
    deadline_s: float = DEFAULT_DEADLINE_S,
) -> TaskState:
    """Poll every ``POLL_S`` until *task_name* reads one of *wanted*; return that state.

    Every other reading, UNKNOWN included, keeps polling: a query that answers neither way
    may settle. At the deadline it raises SchtasksError naming the attempts and the last
    reading, which explains the failure.
    """
    return _poll(ctl, task_name, wanted, deadline_s, read_task)


def _poll(
    ctl: Schtasks,
    task_name: str,
    wanted: frozenset[TaskState],
    deadline_s: float,
    read: ReadState,
) -> TaskState:
    """:func:`wait_for`, taking each reading from *read*."""
    refuse_bad_task_name(task_name)
    _refuse_unwaitable(wanted)
    deadline = ctl.clock() + deadline_s
    attempts = 0
    while True:
        reading = read(ctl, task_name)
        attempts += 1
        if reading.state in wanted:
            return reading.state
        if ctl.clock() >= deadline:
            names = " or ".join(sorted(state.value for state in wanted))
            raise SchtasksError(
                f"{task_name}: never read as {names} in {attempts} attempts over "
                f"{deadline_s:g} s; last read {_describe(reading)}"
            )
        ctl.sleep(POLL_S)


def _run_verb(ctl: Schtasks, argv: list[str]) -> str | None:
    """Run one schtasks verb; return a failure/timeout note or None when exit 0."""
    try:
        done = ctl.run(argv, SCHTASKS_TIMEOUT_S)
    except subprocess.TimeoutExpired as error:
        return f"schtasks {argv[1]} timed out after {error.timeout:g} s"
    except OSError as error:
        raise SchtasksError(
            f"{argv[3]}: could not run schtasks {argv[1]}: {error}"
        ) from error
    if done.returncode == 0:
        return None
    return f"schtasks {argv[1]} exited {done.returncode}: {reason(done.stdout, done.stderr)}"


def _act_then_confirm(
    ctl: Schtasks,
    argv: list[str],
    wanted: frozenset[TaskState],
    deadline_s: float,
    read: ReadState = read_task,
) -> None:
    """Run *argv*, then poll *read* for *wanted*; the verb's failure explains a failed wait."""
    failure = _run_verb(ctl, argv)
    try:
        _poll(ctl, argv[3], wanted, deadline_s, read)
    except SchtasksError as error:
        if failure is None:
            raise
        raise SchtasksError(f"{error}; {failure}") from error


def _validate_xml_path(xml_path: Path) -> None:
    """Refuse relative, option-like, or symlink/reparse XML paths or ancestors."""
    raw = str(xml_path)
    if not xml_path.is_absolute() or raw.startswith("-"):
        raise ValueError(f"xml_path must be an absolute non-option path: {raw!r}")
    for candidate in (xml_path, *xml_path.parents):
        if candidate == candidate.parent:
            continue
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        if atomic_write.is_link_like(
            info.st_mode, getattr(info, "st_file_attributes", 0)
        ):
            raise ValueError(
                f"xml_path and its ancestors must not be symlinks or reparse points: "
                f"{raw!r}"
            )


def install_task(
    ctl: Schtasks,
    *,
    task_name: str,
    xml: str,
    xml_path: Path,
    deadline_s: float = DEFAULT_DEADLINE_S,
) -> None:
    """Write *xml* to *xml_path* as UTF-16, register it, and confirm Task Scheduler has it.

    Raises ValueError for a bad *task_name*, invalid *xml_path*, or unencodable *xml*
    before anything is written; OSError when the XML cannot be written; and SchtasksError
    when ``/Create`` fails or times out, or the task never reads registered.
    """
    argv = _argv(ctl, "/Create", task_name, "/XML", str(xml_path), "/F")
    _validate_xml_path(xml_path)
    try:
        encoded = xml.encode("utf-16")
    except UnicodeEncodeError as error:
        raise ValueError(f"task XML is not encodable as UTF-16: {error}") from error
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    # The "utf-16" codec writes the byte-order mark, which schtasks /XML expects with the
    # declaration's UTF-16 encoding.
    atomic_write.replace_bytes(xml_path, encoded, mode=_XML_MODE)
    failure = _run_verb(ctl, argv)
    if failure is not None:
        raise SchtasksError(f"{task_name}: {failure}")
    wait_for(ctl, task_name, REGISTERED, deadline_s)


def uninstall_task(
    ctl: Schtasks, *, task_name: str, deadline_s: float = DEFAULT_DEADLINE_S
) -> None:
    """Delete *task_name* and confirm it absent; an already-absent task is success."""
    _act_then_confirm(
        ctl,
        _argv(ctl, "/Delete", task_name, "/F"),
        frozenset({TaskState.ABSENT}),
        deadline_s,
    )


def set_task_enabled(
    ctl: Schtasks,
    *,
    task_name: str,
    enabled: bool,
    deadline_s: float = DEFAULT_DEADLINE_S,
) -> None:
    """Switch *task_name* on or off and confirm it: Ready or Running, else Disabled.

    Switching off does not end a running task. It lists as Running until it ends, so its
    definition reading switched off confirms it too.
    """
    switch = "/ENABLE" if enabled else "/DISABLE"
    wanted = ENABLED if enabled else frozenset({TaskState.DISABLED})
    read = read_task if enabled else _read_switching_off
    argv = _argv(ctl, "/Change", task_name, switch)
    _act_then_confirm(ctl, argv, wanted, deadline_s, read)


def run_task(
    ctl: Schtasks, *, task_name: str, deadline_s: float = DEFAULT_DEADLINE_S
) -> None:
    """Start *task_name* now and confirm it reads Running.

    For a long-lived task such as a tray: one that finishes before the first read-back
    reads Ready, and this raises at the deadline.
    """
    _act_then_confirm(
        ctl, _argv(ctl, "/Run", task_name), frozenset({TaskState.RUNNING}), deadline_s
    )


def end_task(
    ctl: Schtasks, *, task_name: str, deadline_s: float = DEFAULT_DEADLINE_S
) -> None:
    """Stop a running *task_name* and confirm it reads Ready or Disabled."""
    _act_then_confirm(ctl, _argv(ctl, "/End", task_name), NOT_RUNNING, deadline_s)


def real_schtasks(
    environ: Mapping[str, str],
) -> Schtasks:  # pragma: no cover - real host seam
    """The Schtasks of this process: the real schtasks.exe, windowless, and real time."""
    if sys.platform != "win32":
        raise SchtasksError("Task Scheduler exists only on Windows")
    return Schtasks(
        run=lambda argv, timeout: run_bounded(argv, timeout=timeout, hide_window=True),
        schtasks_exe=schtasks_path(environ),
        clock=time.monotonic,
        sleep=time.sleep,
    )
