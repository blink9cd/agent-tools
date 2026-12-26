r"""The fixtures schtasks_agent's grouped suites are built on.

Shared across the grouped suites by import. They live here rather than inside one suite
because a fixture reached across suites is what keeps the decomposition honest: the
alternative is near-copies that drift. Every helper is public, since more than one suite
imports it.

Every value is an obvious fake: the task lives under ``\LocalAgents``, the Windows folder
is the default install location, and the logon names are ``EXAMPLE\user``.
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from schtasks_agent import Schtasks  # noqa: E402 - import follows the sys.path bootstrap above

#: The schtasks.exe every fake Schtasks names; the fake never runs it.
EXE = "C:\\Windows\\System32\\schtasks.exe"

#: The task every lifecycle test drives.
TASK = "\\LocalAgents\\local.example.test"

#: The read-back every wait issues.
QUERY = [EXE, "/Query", "/TN", TASK, "/FO", "CSV", "/NH"]

#: One scripted answer: an exit code with stdout and stderr, or an exception run raises.
Answer = tuple[int, str, str] | BaseException


def listed(status: str) -> tuple[int, str, str]:
    """A /Query answer listing TASK with *status* in its Status column."""
    return (0, f'"{TASK}","N/A","{status}"\r\n', "")


READY = listed("Ready")
RUNNING = listed("Running")
DISABLED = listed("Disabled")
CANNOT_FIND = (1, "", "ERROR: The system cannot find the file specified.\r\n")
DENIED = (1, "", "ERROR: Access is denied.\r\n")
OK = (0, "SUCCESS: done.\r\n", "")


class FakeSchtasks:
    """A scripted schtasks: each call pops the next expected argv and its answer.

    ``before_each``, when set, runs before each answer, so a test can observe the disk then.
    """

    def __init__(self, test: unittest.TestCase) -> None:
        self.test = test
        self.script: list[tuple[list[str], Answer]] = []
        self.calls: list[list[str]] = []
        self.timeouts: list[float] = []
        self.now = 0.0
        self.sleeps: list[float] = []
        self.before_each: Callable[[], None] | None = None

    def expect(self, argv: list[str], answer: Answer) -> FakeSchtasks:
        """Queue *answer* for the next call, which must be *argv*."""
        self.script.append((argv, answer))
        return self

    def expect_queries(self, *answers: Answer) -> FakeSchtasks:
        """Queue one /Query of TASK per answer, in order."""
        for answer in answers:
            self.expect(QUERY, answer)
        return self

    def run(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer *argv* from the script, failing the test on an unexpected one."""
        got = list(argv)
        self.calls.append(got)
        self.timeouts.append(timeout)
        if self.before_each is not None:
            self.before_each()
        if not self.script:
            self.test.fail(f"unexpected schtasks call: {got}")
        wanted, answer = self.script.pop(0)
        self.test.assertEqual(wanted, got)
        if isinstance(answer, BaseException):
            raise answer
        code, out, err = answer
        return subprocess.CompletedProcess(got, code, out, err)

    def clock(self) -> float:
        """The fake time, which only sleeping advances."""
        return self.now

    def sleep(self, seconds: float) -> None:
        """Advance the fake time by *seconds*."""
        self.sleeps.append(seconds)
        self.now += seconds

    def ctl(self) -> Schtasks:
        """The Schtasks the library is handed."""
        return Schtasks(
            run=self.run, schtasks_exe=EXE, clock=self.clock, sleep=self.sleep
        )

    def assert_done(self) -> None:
        """Fail when a scripted answer was never asked for."""
        self.test.assertEqual(self.script, [], "scripted schtasks calls never made")
