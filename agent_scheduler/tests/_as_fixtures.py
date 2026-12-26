r"""Shared fixtures for agent_scheduler's grouped test suites.

Every value is an obvious fake: POSIX paths under ``/opt/example`` and ``/var/tmp``,
Windows paths under ``C:\Example``, logon name ``EXAMPLE\user``, and a fixed UTC date.
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

import agent_scheduler  # noqa: E402 - import follows the sys.path bootstrap above
from agent_scheduler import JobSpec  # noqa: E402 - same bootstrap

#: Fixed UTC epoch (2026-01-05T00:00:00Z) so clock-derived dates are deterministic.
FIXED_EPOCH = datetime(2026, 1, 5, tzinfo=timezone.utc).timestamp()
#: Fake uid for launchd targets.
UID = 501
#: Sample job name matching the committed golden files in ``samples/``.
SAMPLE_NAME = "local.example.collector"
#: Default PATH used in the sample and launchd tests.
SAMPLE_PATH = "/usr/local/bin:/usr/bin:/bin"
#: Default environ carrying both POSIX PATH and Windows logon identity.
SAMPLE_ENVIRON: dict[str, str] = {
    "PATH": SAMPLE_PATH,
    "USERDOMAIN": "EXAMPLE",
    "USERNAME": "user",
}
#: Default schtasks.exe path when SYSTEMROOT is unset.
SCHTASKS_EXE = "C:\\Windows\\System32\\schtasks.exe"
#: Path to the committed golden samples directory.
SAMPLES_DIR = _ROOT / "samples"

#: One scripted answer: an exit code with stdout and stderr, or an exception run raises.
Answer = tuple[int, str, str] | BaseException


def sample_spec() -> JobSpec:
    """The 10-minute interval plus logon spec shared by both golden sample files."""
    return JobSpec(
        name=SAMPLE_NAME,
        program="/opt/example/collector",
        arguments=("--mode", "collect"),
        description="Example collector every 10 minutes and at sign-in",
        schedule=agent_scheduler.os_schedule_gen.IntervalSchedule(minutes=10),
        at_login=True,
        working_directory="/opt/example",
        log_dir="/var/tmp/example-logs",
    )


class FakeRunner:
    """Scripted RunCmd with fake clock and sleep; asserts every expected argv in order."""

    def __init__(self, test: unittest.TestCase, *, now: float = FIXED_EPOCH) -> None:
        self.test = test
        self.script: list[tuple[list[str], Answer]] = []
        self.calls: list[list[str]] = []
        self.now = now
        self.sleeps: list[float] = []
        self.before_each: Callable[[], None] | None = None

    def expect(self, argv: list[str], answer: Answer) -> FakeRunner:
        """Queue *answer* for the next call, which must equal *argv*."""
        self.script.append((argv, answer))
        return self

    def run(
        self, argv: Sequence[str], _timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer *argv* from the script, failing the test on any unexpected call."""
        got = list(argv)
        self.calls.append(got)
        if self.before_each is not None:
            self.before_each()
        if not self.script:
            self.test.fail(f"unexpected command call: {got}")
        wanted, answer = self.script.pop(0)
        self.test.assertEqual(wanted, got)
        if isinstance(answer, BaseException):
            raise answer
        code, out, err = answer
        return subprocess.CompletedProcess(got, code, out, err)

    def clock(self) -> float:
        """Current fake epoch time, advanced only by sleep."""
        return self.now

    def sleep(self, seconds: float) -> None:
        """Record *seconds* and advance fake time."""
        self.sleeps.append(seconds)
        self.now += seconds

    def assert_done(self) -> None:
        """Fail if any scripted call was never issued."""
        self.test.assertEqual(self.script, [], "scripted calls never made")
