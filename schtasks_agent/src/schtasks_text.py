r"""Read ``schtasks /Query`` answers: a task's state, and whether it is switched off.

Private to schtasks_agent, which re-exports what it needs: callers import from there.

``/Query`` has no exit code that means "absent", so a failed query is read by its words:
``cannot find`` on either stream, case-insensitively, is absent. That is the English
wording, matched on purpose and no further. A non-English Windows words it otherwise, so
there an absent task reads UNKNOWN, and a wait on it fails loudly at its deadline rather
than reporting a false clean answer.

A ``/FO CSV /NH`` query that succeeds is read off its first CSV row's Status column
(columns: TaskName, Next Run Time, Status). Only ``Ready``, ``Running`` and ``Disabled``
are known; any other value reads UNKNOWN with the raw value in ``why``, so a new or
localized status is shown, never guessed at.

A task switched off while it runs still lists as ``Running``, so the Status column cannot
show its switch. ``reads_switched_off`` reads that from the ``/XML`` definition instead.
"""

from __future__ import annotations

import csv
import enum
import io
import re
from dataclasses import dataclass
from typing import Final


class TaskState(enum.Enum):
    """What one ``/Query`` says about a task."""

    READY = "ready"
    RUNNING = "running"
    DISABLED = "disabled"
    ABSENT = "absent"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class TaskReading:
    """One ``/Query`` read: the state, and why it is unknown (``""`` for any other)."""

    state: TaskState
    why: str


#: Anchored English stderr wording for a task or folder that is not registered.
_ABSENT_LINE_RE: Final = re.compile(
    r"\Aerror:\s+the system cannot find the (?:file|path) specified\.?\Z",
    re.IGNORECASE,
)
_ANSI_CSI_RE: Final = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_CTRL_RE: Final = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_MAX_DETAIL_CHARS: Final = 200
#: The tags around a definition's settings. ``<IdleSettings>`` and the like do not match.
_SETTINGS_OPEN: Final = "<Settings>"
_SETTINGS_CLOSE: Final = "</Settings>"
_SWITCHED_OFF_RE: Final = re.compile(r"<Enabled>\s*false\s*</Enabled>")
#: The Status column's index in a ``/FO CSV /NH`` row.
STATUS_COLUMN: Final = 2
#: The Status values this reader knows, casefolded, and the state each means.
KNOWN_STATUSES: Final = {
    "ready": TaskState.READY,
    "running": TaskState.RUNNING,
    "disabled": TaskState.DISABLED,
}


def _sanitize_cap(text: str) -> str:
    """Strip ANSI CSI sequences, replace control chars, and cap length."""
    cleaned = _CTRL_RE.sub(" ", _ANSI_CSI_RE.sub("", text)).strip()
    if len(cleaned) <= _MAX_DETAIL_CHARS:
        return cleaned
    return cleaned[: _MAX_DETAIL_CHARS - 3] + "..."


def cannot_find(out: str, err: str) -> bool:
    """Whether schtasks reported the task as not registered on stderr."""
    _ = out
    return any(_ABSENT_LINE_RE.fullmatch(line.strip()) for line in err.splitlines())


def reason(out: str, err: str) -> str:
    """The sanitized, length-capped explanation schtasks gave: stderr, else stdout."""
    return _sanitize_cap(err.strip() or out.strip())


def status_column(out: str) -> str | None:
    """The Status field of the first non-blank CSV row in *out*, or None when there is none.

    Iterates lazily over *out* so large outputs never allocate every row. A row csv
    cannot parse (a field past its size limit) is None too.
    """
    try:
        for row in csv.reader(io.StringIO(out)):
            if row:
                return row[STATUS_COLUMN] if len(row) > STATUS_COLUMN else None
    except csv.Error:
        return None
    return None


def _failed_query(returncode: int, out: str, err: str) -> TaskReading:
    """A non-zero ``/Query``: absent on the English wording, else unknown with its reason."""
    if cannot_find(out, err):
        return TaskReading(TaskState.ABSENT, "")
    said = reason(out, err)
    why = f"exit {returncode}: {said}" if said else f"exit {returncode}"
    return TaskReading(TaskState.UNKNOWN, why)


# fuzz-target
def read_query(returncode: int, out: str, err: str) -> TaskReading:
    """Read one ``/Query /FO CSV /NH`` answer; never raises.

    ``why`` is set exactly when the state is unknown: the unreadable row, the unknown
    Status value (quoted), or the exit code with schtasks' own words.
    """
    if returncode != 0:
        return _failed_query(returncode, out, err)
    status = status_column(out)
    if status is None:
        return TaskReading(
            TaskState.UNKNOWN,
            f"unreadable schtasks row: {_sanitize_cap(out.strip())!r}",
        )
    known = KNOWN_STATUSES.get(status.strip().casefold())
    if known is None:
        return TaskReading(
            TaskState.UNKNOWN, f"unrecognized status {_sanitize_cap(status)!r}"
        )
    return TaskReading(known, "")


# fuzz-target
def reads_switched_off(xml: str) -> bool:
    r"""Whether a ``/Query /XML`` definition says its task is switched off; never raises.

    Only the text between the settings tags counts, because every trigger has an ``Enabled``
    of its own. Text search, not an XML parser: schtasks prints a UTF-16 declaration over
    single-byte text with ``\r\r\n`` line ends, which a strict parser may refuse. A
    definition without whole settings, or without the element, is not known to be off.
    """
    _, _, after_open = xml.partition(_SETTINGS_OPEN)
    inside, close, _ = after_open.partition(_SETTINGS_CLOSE)
    return bool(close) and _SWITCHED_OFF_RE.search(inside) is not None
