r"""List one Task Scheduler folder through its COM interface, run by Windows PowerShell.

Private to schtasks_agent, which re-exports what it needs: callers import from there.

``schtasks /Query`` is documented for one named task, not for a folder; its words are
localized, and it prints a task once per trigger. The ``Schedule.Service`` COM object
documents numeric states and result codes and gives each task once, so the listing reads
those instead. The script looks the folder up among the root's subfolders, so a folder that
does not exist is an empty listing rather than an error to interpret. It writes one UTF-8
line per task and a closing ``end``, so an answer cut short is never read as a short list.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import Final

from schtasks_text import TaskState

#: PowerShell's place under the System32 folder that also holds schtasks.exe.
_POWERSHELL_PARTS: Final = ("WindowsPowerShell", "v1.0", "powershell.exe")
#: One plain folder name: nothing a path, a quote or a second statement could be made of.
_FOLDER_RE: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_FOLDER_MARK: Final = "__FOLDER__"
_END: Final = "end"
#: One task's line: state, signed last result, then the name, which may hold anything else.
_TASK_RE: Final = re.compile(r"task\|([0-9]{1,2})\|(-?[0-9]{1,10})\|(.+)")
_UINT32: Final = 0xFFFFFFFF
#: TASK_STATE's documented values. A queued task is registered and not yet running.
_STATES: Final = {
    1: TaskState.DISABLED,
    2: TaskState.READY,
    3: TaskState.READY,
    4: TaskState.RUNNING,
}
#: ``GetTasks(1)`` includes hidden tasks. The frames go to the raw output stream as bytes:
#: ``[Console]::Out`` would encode a name in the console's code page, while the reader
#: decodes UTF-8, and setting the console's encoding can throw where there is no console.
#: Progress is silenced first, because PowerShell writes it to a redirected stderr as XML,
#: ahead of the one line that says what failed. Windows PowerShell 5.1 runs this.
_SCRIPT: Final = """\
$ProgressPreference = 'SilentlyContinue'
$ErrorActionPreference = 'Stop'
try {
    $stdout = [Console]::OpenStandardOutput()
    function Write-Frame([string]$Text) {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($Text + "`r`n")
        $stdout.Write($bytes, 0, $bytes.Length)
        $stdout.Flush()
    }
    $service = New-Object -ComObject Schedule.Service
    $service.Connect()
    $folders = @(
        $service.GetFolder('\\').GetFolders(0) |
            Where-Object { $_.Name -eq '__FOLDER__' }
    )
    foreach ($folder in $folders) {
        foreach ($task in $folder.GetTasks(1)) {
            $frame = 'task|{0}|{1}|' -f [int]$task.State, [int64]$task.LastTaskResult
            Write-Frame ($frame + $task.Name)
        }
    }
    Write-Frame 'end'
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
exit 0
"""


@dataclass(frozen=True)
class ListedTask:
    """One registered task: its name in the folder, its state and its last result."""

    name: str
    state: TaskState
    last_result: int


def listing_argv(schtasks_exe: str, folder: str) -> list[str]:
    """The PowerShell command that lists *folder*; ValueError unless it is one plain name."""
    if _FOLDER_RE.fullmatch(folder) is None:
        raise ValueError(f"not a single Task Scheduler folder name: {folder!r}")
    powershell = PureWindowsPath(schtasks_exe).parent.joinpath(*_POWERSHELL_PARTS)
    script = _SCRIPT.replace(_FOLDER_MARK, folder)
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return [
        str(powershell),
        "-NoProfile",
        "-NonInteractive",
        "-EncodedCommand",
        encoded,
    ]


# fuzz-target
def read_listing(out: str) -> tuple[ListedTask, ...] | None:
    """The tasks in the script's output, sorted by name; None when it is not whole."""
    lines = [line for line in out.split("\n") if line.strip()]
    if not lines or lines[-1].strip() != _END:
        return None
    tasks: list[ListedTask] = []
    for line in lines[:-1]:
        found = _TASK_RE.fullmatch(line.strip())
        if found is None:
            return None
        state = _STATES.get(int(found[1]), TaskState.UNKNOWN)
        tasks.append(ListedTask(found[3], state, int(found[2]) & _UINT32))
    return tuple(sorted(tasks, key=lambda task: task.name))
