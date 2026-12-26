r"""Tests for ``list_tasks``: the script it runs, the answer it reads, and each failure.

Most tests answer for PowerShell with a fake. Where a PowerShell is installed, the generated
script also runs for real against a stand-in for the ``Schedule.Service`` object, so its
logic and its output bytes are proven without a Task Scheduler, and never reach a real one.
"""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import schtasks_list  # noqa: E402 - import follows the bootstrap above
from _schtasks_fixtures import EXE  # noqa: E402 - beside this module
from hypothesis import HealthCheck, given, settings  # noqa: E402 - as above
from hypothesis import strategies as st  # noqa: E402 - as above
from schtasks_agent import (  # noqa: E402 - as above
    SCHTASKS_TIMEOUT_S,
    ListedTask,
    Schtasks,
    SchtasksError,
    TaskState,
    list_tasks,
)
from bounded_run import run_bounded  # noqa: E402 - importing schtasks_agent finds it

# The determinism convention fuzz_gate documents, as in test_schtasks_text: the coverage gate
# runs this property too, so random examples or a wall-clock deadline would make it flaky.
settings.register_profile(
    "deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")

POWERSHELL = "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"

#: The whole script for the folder LocalAgents, restated so that any change to it is seen.
EXPECTED_SCRIPT = r"""$ProgressPreference = 'SilentlyContinue'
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
        $service.GetFolder('\').GetFolders(0) |
            Where-Object { $_.Name -eq 'LocalAgents' }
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

#: Windows PowerShell, the script's real host, where there is one; else PowerShell 7.
SHELL = shutil.which("powershell") or shutil.which("pwsh")
#: Generous, since a cold PowerShell on a loaded machine can take many seconds to start.
SHELL_TIMEOUT_S = 120.0
#: Two names the console's code page would spoil: one Latin-1 can hold, and one it cannot.
ACCENTED = "local.caf\u00e9"
JAPANESE = "local.\u65e5\u672c"

#: Put before the script: a function outranks a cmdlet of the same name, so this New-Object
#: is the one the script calls. The stand-in answers only as the documented object would: it
#: must be connected, its root is ``\\``, and a hidden task needs GetTasks(1). The Latin-1
#: console stands for a Windows code page; a host with no console refuses it, harmlessly.
STAND_IN = r"""
try { [Console]::OutputEncoding = [System.Text.Encoding]::GetEncoding(28591) } catch { }
function New-Task($Name, $State, $Result) {
    [pscustomobject]@{ Name = $Name; State = $State; LastTaskResult = $Result }
}
function New-Folder($Name, $Shown, $Hidden) {
    $folder = [pscustomobject]@{ Name = $Name; Shown = $Shown; Hidden = $Hidden }
    $folder | Add-Member -PassThru ScriptMethod GetTasks {
        param($flags)
        $this.Shown
        if ($flags -eq 1) { $this.Hidden }
    }
}
function New-Object([string]$ComObject) {
    if ($ComObject -ne 'Schedule.Service') { throw "no stand-in for $ComObject" }
    $service = [pscustomobject]@{ Connected = $false }
    $service | Add-Member ScriptMethod Connect { $this.Connected = $true }
    $service | Add-Member -PassThru ScriptMethod GetFolder {
        param($path)
        if (-not $this.Connected) { throw 'not connected' }
        if ($path -ne '\') { throw "no such folder: $path" }
        [pscustomobject]@{} | Add-Member -PassThru ScriptMethod GetFolders {
            param($flags)
            New-Folder 'Other' @(New-Task 'local.other' 3 0) @()
            New-Folder 'LocalAgents' @(
                (New-Task "local.caf$([char]0xe9)" 4 267009),
                (New-Task "local.$([char]0x65e5)$([char]0x672c)" 1 -2147024894)
            ) @(New-Task 'local.hidden' 3 1)
        }
    }
}
"""
#: Put in the same place, for a scheduler that refuses.
REFUSING = "function New-Object { throw 'Access is denied.' }\n"


def answering(
    out: str = "", code: int = 0, err: str = "", raises: Exception | None = None
) -> tuple[Schtasks, list[tuple[list[str], float]]]:
    """A Schtasks whose one run answers as told, and each argv and timeout it was given."""
    calls: list[tuple[list[str], float]] = []

    def run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        calls.append((list(argv), timeout))
        if raises is not None:
            raise raises
        return subprocess.CompletedProcess(list(argv), code, out, err)

    return Schtasks(run, EXE, lambda: 0.0, lambda _s: None), calls


def script_in(argv: Sequence[str]) -> str:
    """The script an ``-EncodedCommand`` argv carries, as its last argument."""
    return base64.b64decode(argv[-1]).decode("utf-16-le")


def hosted_by(shell: str, prelude: str) -> Schtasks:
    """A Schtasks that runs the real command line in *shell*, with *prelude* put first.

    The answer comes back through ``run_bounded``, the decoder ``real_schtasks`` uses.
    """
    # Set only for the child: an installed PowerShell 7 otherwise reports each start.
    env = {**os.environ, "POWERSHELL_TELEMETRY_OPTOUT": "1"}

    def run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        del timeout  # ListTasksTest pins it; a loaded test host needs longer
        script = (prelude + script_in(argv)).encode("utf-16-le")
        encoded = base64.b64encode(script).decode("ascii")
        return run_bounded(
            [shell, *argv[1:-1], encoded], timeout=SHELL_TIMEOUT_S, env=env
        )

    return Schtasks(run, EXE, lambda: 0.0, lambda _s: None)


class ListTasksTest(unittest.TestCase):
    def test_reads_every_state_sorted_by_name(self) -> None:
        ctl, _ = answering(
            "task|3|0|local.b\r\ntask|4|267009|local.a\r\ntask|1|1|local.c\r\n"
            "task|2|0|local.d\r\ntask|0|0|local.e\r\nend\r\n"
        )
        self.assertEqual(
            list_tasks(ctl, "LocalAgents"),
            (
                ListedTask("local.a", TaskState.RUNNING, 267009),
                ListedTask("local.b", TaskState.READY, 0),
                ListedTask("local.c", TaskState.DISABLED, 1),
                ListedTask("local.d", TaskState.READY, 0),
                ListedTask("local.e", TaskState.UNKNOWN, 0),
            ),
        )

    def test_a_missing_folder_lists_nothing(self) -> None:
        ctl, _ = answering("end\r\n")
        self.assertEqual(list_tasks(ctl, "LocalAgents"), ())

    def test_a_negative_result_is_shown_unsigned(self) -> None:
        ctl, _ = answering("task|3|-2147024894|local.a\nend\n")
        self.assertEqual(list_tasks(ctl, "LocalAgents")[0].last_result, 0x80070002)

    def test_runs_powershell_beside_schtasks_once_and_bounded(self) -> None:
        ctl, calls = answering("end\n")
        list_tasks(ctl, "LocalAgents")
        [(argv, timeout)] = calls
        self.assertEqual(timeout, SCHTASKS_TIMEOUT_S)
        self.assertEqual(len(argv), 5)
        self.assertEqual(
            argv[:4], [POWERSHELL, "-NoProfile", "-NonInteractive", "-EncodedCommand"]
        )

    def test_the_script_is_exactly_the_reviewed_one(self) -> None:
        ctl, calls = answering("end\n")
        list_tasks(ctl, "LocalAgents")
        self.assertEqual(script_in(calls[0][0]), EXPECTED_SCRIPT)

    def test_refuses_a_folder_that_is_not_one_plain_name(self) -> None:
        ctl, calls = answering("end\n")
        for bad in ("", "\\LocalAgents", "a\\b", "a'b", "a b", "..", "a\n"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                list_tasks(ctl, bad)
        self.assertEqual(calls, [])

    def test_a_truncated_or_unreadable_answer_is_an_error(self) -> None:
        for out in ("", "task|3|0|local.a\n", "nonsense\nend\n", "task|x|0|a\nend\n"):
            with self.subTest(out=out), self.assertRaises(SchtasksError):
                list_tasks(answering(out)[0], "LocalAgents")

    def test_a_failed_run_says_why(self) -> None:
        cases = (
            (answering(code=1, err="Access is denied.")[0], "Access is denied"),
            (answering(code=1)[0], "exit 1"),
            (answering(raises=subprocess.TimeoutExpired("x", 30))[0], "timed out"),
            (answering(raises=OSError("no such file"))[0], "could not run"),
        )
        for ctl, said in cases:
            with self.subTest(said=said), self.assertRaisesRegex(SchtasksError, said):
                list_tasks(ctl, "LocalAgents")


@unittest.skipIf(SHELL is None, "no PowerShell on PATH to run the script in")
class ScriptTest(unittest.TestCase):
    """The generated script, run by a real PowerShell against the stand-in object."""

    def test_lists_shown_and_hidden_tasks_with_their_names_intact(self) -> None:
        self.assertEqual(
            list_tasks(hosted_by(str(SHELL), STAND_IN), "LocalAgents"),
            (
                ListedTask(ACCENTED, TaskState.RUNNING, 267009),
                ListedTask("local.hidden", TaskState.READY, 1),
                ListedTask(JAPANESE, TaskState.DISABLED, 0x80070002),
            ),
        )

    def test_a_missing_folder_lists_nothing(self) -> None:
        ctl = hosted_by(str(SHELL), STAND_IN)
        self.assertEqual(list_tasks(ctl, "NoSuchFolder"), ())

    def test_a_refusal_is_the_error_it_reports(self) -> None:
        ctl = hosted_by(str(SHELL), REFUSING)
        with self.assertRaisesRegex(SchtasksError, "failed: Access is denied"):
            list_tasks(ctl, "LocalAgents")


class FuzzTest(unittest.TestCase):
    @given(st.text())
    def test_fuzz_read_listing(self, out: str) -> None:
        """Any text either parses into tasks or is None; nothing is raised."""
        found = schtasks_list.read_listing(out)
        self.assertTrue(found is None or all(task.name for task in found))


if __name__ == "__main__":
    unittest.main()
