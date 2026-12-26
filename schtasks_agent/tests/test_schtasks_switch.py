r"""Switching a task off and on, running it now, and ending it, against a fake schtasks.

Each verb's exit code is only kept to explain a read-back that fails: the ``/Query``
Status column is the confirmation. Built on the same scripted fake as the lifecycle suite.
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _schtasks_fixtures import (  # noqa: E402 - import follows the sys.path bootstrap above
    DENIED,
    DISABLED,
    EXE,
    OK,
    READY,
    RUNNING,
    TASK,
    FakeSchtasks,
)
from schtasks_agent import (  # noqa: E402 - same bootstrap
    POLL_S,
    SCHTASKS_TIMEOUT_S,
    SchtasksError,
    definition_is_off,
    end_task,
    run_task,
    set_task_enabled,
)

_DISABLE = [EXE, "/Change", "/TN", TASK, "/DISABLE"]
_ENABLE = [EXE, "/Change", "/TN", TASK, "/ENABLE"]
_DEFINITION = [EXE, "/Query", "/TN", TASK, "/XML"]
_RUN = [EXE, "/Run", "/TN", TASK]
_END = [EXE, "/End", "/TN", TASK]


def _definition(enabled: str) -> tuple[int, str, str]:
    """An ``/XML`` answer whose settings hold *enabled*, with schtasks' own line ends."""
    lines = (
        '<?xml version="1.0" encoding="UTF-16"?>',
        "<Task>",
        "  <Triggers><LogonTrigger><Enabled>true</Enabled></LogonTrigger></Triggers>",
        "  <Settings>",
        f"    <Enabled>{enabled}</Enabled>",
        "  </Settings>",
        "</Task>",
    )
    return (0, "\r\r\n".join(lines), "")


class SetEnabledTest(unittest.TestCase):
    """``/Change /ENABLE`` or ``/DISABLE``, confirmed by the Status column."""

    def test_disable_waits_for_disabled(self) -> None:
        fake = FakeSchtasks(self).expect(_DISABLE, OK)
        fake.expect_queries(READY, DISABLED)
        set_task_enabled(fake.ctl(), task_name=TASK, enabled=False)
        self.assertEqual(fake.sleeps, [POLL_S])
        fake.assert_done()

    def test_disable_accepts_a_running_task_whose_definition_is_off(self) -> None:
        # Regression guard: a task switched off while it runs lists as Running until it
        # ends, so waiting for Disabled alone failed at the deadline.
        fake = FakeSchtasks(self).expect(_DISABLE, OK).expect_queries(RUNNING)
        fake.expect(_DEFINITION, _definition("false"))
        set_task_enabled(fake.ctl(), task_name=TASK, enabled=False, deadline_s=0)
        self.assertEqual(fake.sleeps, [])
        self.assertEqual(fake.timeouts[-1], SCHTASKS_TIMEOUT_S)
        fake.assert_done()

    def test_disable_refuses_a_running_task_whose_definition_is_on(self) -> None:
        fake = FakeSchtasks(self).expect(_DISABLE, DENIED)
        for _ in range(2):
            fake.expect_queries(RUNNING).expect(_DEFINITION, _definition("true"))
        with self.assertRaisesRegex(
            SchtasksError,
            "disabled in 2 attempts.*last read running; schtasks /Change exited 1",
        ):
            set_task_enabled(fake.ctl(), task_name=TASK, enabled=False, deadline_s=0.5)
        fake.assert_done()

    def test_an_unanswered_definition_query_polls_again(self) -> None:
        # A failed query's output is never trusted, even when it reads as switched off.
        _, switched_off, _ = _definition("false")
        for answer in (
            subprocess.TimeoutExpired(_DEFINITION, SCHTASKS_TIMEOUT_S),
            OSError("no schtasks"),
            (1, switched_off, "ERROR: Access is denied."),
        ):
            with self.subTest(answer=answer):
                fake = FakeSchtasks(self).expect(_DISABLE, OK)
                fake.expect_queries(RUNNING).expect(_DEFINITION, answer)
                fake.expect_queries(RUNNING).expect(_DEFINITION, _definition("false"))
                set_task_enabled(fake.ctl(), task_name=TASK, enabled=False)
                self.assertEqual(fake.sleeps, [POLL_S])
                fake.assert_done()

    def test_enable_accepts_ready_or_running(self) -> None:
        for answer in (READY, RUNNING):
            with self.subTest(answer=answer):
                fake = FakeSchtasks(self).expect(_ENABLE, OK)
                fake.expect_queries(DISABLED, answer)
                set_task_enabled(fake.ctl(), task_name=TASK, enabled=True)
                fake.assert_done()

    def test_a_failed_change_explains_a_switch_that_never_took(self) -> None:
        fake = FakeSchtasks(self).expect(_DISABLE, DENIED)
        fake.expect_queries(READY, READY)
        with self.assertRaisesRegex(
            SchtasksError, "disabled.*last read ready; schtasks /Change exited 1"
        ):
            set_task_enabled(fake.ctl(), task_name=TASK, enabled=False, deadline_s=0.5)

    def test_a_failed_change_on_an_already_switched_task_is_success(self) -> None:
        # The read-back, not the exit, is the confirmation.
        fake = FakeSchtasks(self).expect(_ENABLE, DENIED).expect_queries(READY)
        set_task_enabled(fake.ctl(), task_name=TASK, enabled=True)
        fake.assert_done()


class DefinitionIsOffTest(unittest.TestCase):
    """The switch read from the definition, which a running task's Status hides."""

    def test_only_an_answered_switched_off_definition_is_off(self) -> None:
        _, switched_off, _ = _definition("false")
        for name, answer, expected in (
            ("off", _definition("false"), True),
            ("on", _definition("true"), False),
            ("failed", (1, switched_off, "ERROR: Access is denied."), False),
            ("timed out", subprocess.TimeoutExpired(_DEFINITION, 1), False),
            ("not runnable", OSError("no schtasks"), False),
        ):
            with self.subTest(name):
                fake = FakeSchtasks(self).expect(_DEFINITION, answer)
                self.assertIs(definition_is_off(fake.ctl(), TASK), expected)
                self.assertEqual(fake.timeouts, [SCHTASKS_TIMEOUT_S])
                fake.assert_done()

    def test_a_name_that_is_not_a_task_path_is_refused_before_any_call(self) -> None:
        with self.assertRaises(ValueError):
            definition_is_off(FakeSchtasks(self).ctl(), "\\Folder\\..\\task")


class RunAndEndTest(unittest.TestCase):
    """``/Run`` waits for Running; ``/End`` waits for a state that is not running."""

    def test_run_waits_for_running(self) -> None:
        fake = FakeSchtasks(self).expect(_RUN, OK)
        fake.expect_queries(READY, READY, RUNNING)
        run_task(fake.ctl(), task_name=TASK)
        self.assertEqual(fake.timeouts[0], SCHTASKS_TIMEOUT_S)
        fake.assert_done()

    def test_run_that_never_reads_running_raises(self) -> None:
        fake = FakeSchtasks(self).expect(_RUN, OK).expect_queries(READY, READY)
        with self.assertRaisesRegex(SchtasksError, "running.*2 attempts"):
            run_task(fake.ctl(), task_name=TASK, deadline_s=0.5)

    def test_end_waits_until_not_running(self) -> None:
        for answer in (READY, DISABLED):
            with self.subTest(answer=answer):
                fake = FakeSchtasks(self).expect(_END, OK)
                fake.expect_queries(RUNNING, answer)
                end_task(fake.ctl(), task_name=TASK)
                fake.assert_done()

    def test_a_timed_out_end_is_left_to_the_read_back(self) -> None:
        fake = FakeSchtasks(self).expect(
            _END, subprocess.TimeoutExpired(_END, SCHTASKS_TIMEOUT_S)
        )
        fake.expect_queries(RUNNING, RUNNING)
        with self.assertRaises(SchtasksError) as caught:
            end_task(fake.ctl(), task_name=TASK, deadline_s=0.5)
        self.assertIn("last read running", str(caught.exception))
        self.assertIn("/End timed out", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
