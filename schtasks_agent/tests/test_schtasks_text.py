r"""The ``/Query /FO CSV /NH`` reader: one answer read as a TaskReading, never raising.

Pure text in, reading out, so no fake schtasks is needed. The property test pairs with the
``# fuzz-target`` on ``read_query``: hand-picked answers prove each path ran, and the
property covers the input space a parser of another program's output has to survive.
"""

from __future__ import annotations

import csv
import sys
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from schtasks_agent import TaskReading, TaskState, read_query  # noqa: E402 - import follows the sys.path bootstrap above
from schtasks_text import reads_switched_off  # noqa: E402 - schtasks_agent put src/ on sys.path

# The determinism convention fuzz_gate documents: this property is also run by the
# coverage gate, so a randomized profile would make it flaky. deadline=None because a
# per-example wall-clock deadline measures machine load, not correctness; too_slow is
# suppressed because a cold cache pays Hypothesis's one-time setup on the first draw.
settings.register_profile(
    "deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")

_ROW = '"\\LocalAgents\\local.example.test","N/A","{}"\r\n'


class StatusTest(unittest.TestCase):
    """Exit 0: the Status column decides, and only three values are known."""

    def test_each_known_status_reads_its_state(self) -> None:
        for status, state in (
            ("Ready", TaskState.READY),
            ("Running", TaskState.RUNNING),
            ("Disabled", TaskState.DISABLED),
        ):
            with self.subTest(status=status):
                self.assertEqual(
                    read_query(0, _ROW.format(status), ""), TaskReading(state, "")
                )

    def test_status_case_and_padding_do_not_matter(self) -> None:
        reading = read_query(0, _ROW.format(" READY "), "")
        self.assertEqual(reading, TaskReading(TaskState.READY, ""))

    def test_a_status_outside_the_known_set_is_unknown_with_the_raw_value(self) -> None:
        for status in ("Queued", "Could not start", "Bereit", ""):
            with self.subTest(status=status):
                reading = read_query(0, _ROW.format(status), "")
                self.assertIs(reading.state, TaskState.UNKNOWN)
                self.assertIn(repr(status), reading.why)

    def test_a_leading_blank_line_is_skipped(self) -> None:
        reading = read_query(0, "\r\n" + _ROW.format("Ready"), "")
        self.assertIs(reading.state, TaskState.READY)

    def test_only_the_first_row_counts(self) -> None:
        text = _ROW.format("Running") + _ROW.format("Ready")
        self.assertIs(read_query(0, text, "").state, TaskState.RUNNING)

    def test_an_unreadable_row_is_unknown(self) -> None:
        for out in ("", "\r\n", '"only","two"\r\n'):
            with self.subTest(out=out):
                reading = read_query(0, out, "")
                self.assertIs(reading.state, TaskState.UNKNOWN)
                self.assertIn("unreadable schtasks row", reading.why)

    def test_a_field_past_the_csv_limit_is_unknown_not_a_crash(self) -> None:
        # Regression guard: csv.reader raises csv.Error for a field longer than its
        # limit, and a reader of another program's output must never raise.
        huge = "x" * (csv.field_size_limit() + 1)
        reading = read_query(0, f'"{huge}","N/A","Ready"\r\n', "")
        self.assertIs(reading.state, TaskState.UNKNOWN)
        self.assertIn("unreadable schtasks row", reading.why)


class FailureTest(unittest.TestCase):
    """A non-zero exit: English ``cannot find`` is absent; anything else is unknown."""

    def test_cannot_find_on_stderr_is_absent(self) -> None:
        reading = read_query(1, "", "ERROR: The system cannot find the file specified.")
        self.assertEqual(reading, TaskReading(TaskState.ABSENT, ""))

    def test_cannot_find_on_stderr_case_insensitive_and_path_variant(self) -> None:
        for err in (
            "ERROR: The system CANNOT FIND the file specified.",
            "ERROR: The system cannot find the path specified.\r\n",
        ):
            with self.subTest(err=err):
                self.assertIs(read_query(1, "", err).state, TaskState.ABSENT)

    def test_unrelated_cannot_find_or_stdout_only_reads_unknown(self) -> None:
        for out, err in (
            ("ERROR: The system cannot find the file specified.", ""),
            ("", "ERROR: cannot find helper.dll"),
            ("", "ERROR: The system cannot find the file specified. extra"),
        ):
            with self.subTest(out=out, err=err):
                self.assertIs(read_query(1, out, err).state, TaskState.UNKNOWN)

    def test_reason_and_why_are_sanitized_and_capped(self) -> None:
        long_err = "ERROR: \x1b[31mbad\x1b[0m\r\n" + ("x" * 400)
        reading = read_query(1, "", long_err)
        self.assertIs(reading.state, TaskState.UNKNOWN)
        self.assertNotIn("\x1b", reading.why)
        self.assertLessEqual(len(reading.why), 260)
        long_row = "y" * 400
        reading2 = read_query(0, long_row, "")
        self.assertIs(reading2.state, TaskState.UNKNOWN)
        self.assertLessEqual(len(reading2.why), 260)

    def test_other_failure_is_unknown_naming_exit_and_reason(self) -> None:
        reading = read_query(1, "", "ERROR: Access is denied.\r\n")
        self.assertEqual(
            reading,
            TaskReading(TaskState.UNKNOWN, "exit 1: ERROR: Access is denied."),
        )

    def test_reason_falls_back_to_stdout(self) -> None:
        reading = read_query(5, "ERROR: busy\r\n", "")
        self.assertEqual(reading.why, "exit 5: ERROR: busy")

    def test_a_silent_failure_names_only_its_exit(self) -> None:
        self.assertEqual(
            read_query(3, "\r\n", " "), TaskReading(TaskState.UNKNOWN, "exit 3")
        )

    def test_a_localized_absent_message_reads_unknown(self) -> None:
        # Owner ruling: only the English wording is matched, so a non-English Windows
        # reads unknown and a wait fails loudly instead of reporting a false absent.
        localized = "FEHLER: Das System kann die angegebene Datei nicht finden."
        reading = read_query(1, "", localized)
        self.assertIs(reading.state, TaskState.UNKNOWN)
        self.assertIn(localized, reading.why)

    def test_exit_zero_with_cannot_find_text_is_not_absent(self) -> None:
        # Only a failed query can say absent; exit 0 is always read off the row.
        reading = read_query(0, "", "cannot find")
        self.assertIs(reading.state, TaskState.UNKNOWN)


class SwitchedOffTest(unittest.TestCase):
    """The ``/XML`` definition: only the settings' own ``Enabled`` is the switch."""

    def test_settings_switched_off(self) -> None:
        for xml in (
            "<Settings><Enabled>false</Enabled></Settings>",
            "<Settings>\r\r\n  <Enabled> false </Enabled>\r\r\n</Settings>",
        ):
            with self.subTest(xml=xml):
                self.assertTrue(reads_switched_off(xml))

    def test_anything_else_is_not_switched_off(self) -> None:
        trigger_off = "<LogonTrigger><Enabled>false</Enabled></LogonTrigger>"
        for xml in (
            "",
            f"{trigger_off}<Settings><Enabled>true</Enabled></Settings>",
            f"{trigger_off}<Settings></Settings>",
            f"<Settings></Settings>{trigger_off}",
            "<Settings><Hidden>false</Hidden></Settings>",
            "<Settings><Enabled>false</Enabled>",
            trigger_off,
        ):
            with self.subTest(xml=xml):
                self.assertFalse(reads_switched_off(xml))


@given(st.integers(min_value=-(2**31), max_value=2**32), st.text(), st.text())
def test_fuzz_read_query(returncode: int, out: str, err: str) -> None:
    """Never raises; ``why`` is set exactly when the state is unknown; exit 0 is never absent."""
    reading = read_query(returncode, out, err)
    assert isinstance(reading.state, TaskState)
    assert (reading.why != "") == (reading.state is TaskState.UNKNOWN)
    if returncode == 0:
        assert reading.state is not TaskState.ABSENT
    else:
        assert reading.state in (TaskState.ABSENT, TaskState.UNKNOWN)


# Task Scheduler escapes "<" in every value, so free text can never open an element.
_VALUE_TEXT = st.text(st.characters(exclude_characters="<"))


@given(_VALUE_TEXT, _VALUE_TEXT, st.booleans())
def test_fuzz_reads_switched_off(before: str, after: str, off: bool) -> None:
    """Never raises, and text around the settings never changes the answer."""
    assert not reads_switched_off(before)
    switch = "false" if off else "true"
    settings_xml = f"<Settings><Enabled>{switch}</Enabled></Settings>"
    assert reads_switched_off(f"{before}{settings_xml}{after}") is off


class ReaderPropertyTest(unittest.TestCase):
    """Runs the module-level properties under unittest, which collects only TestCase methods.

    Each property stays a module-level function because ``fuzz_gate --explore`` reaches it
    by name on the imported module.
    """

    def test_the_read_query_property_holds(self) -> None:
        test_fuzz_read_query()

    def test_the_reads_switched_off_property_holds(self) -> None:
        test_fuzz_reads_switched_off()


if __name__ == "__main__":
    unittest.main()
