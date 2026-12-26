r"""Reading a task, waiting on it, and installing and uninstalling it, against a fake schtasks.

Every schtasks call goes through ``FakeSchtasks``, which answers each expected argv from a
queue and fails the test on any other, so each test pins the order of the calls and that
nothing else ran. Its clock advances only when the library sleeps. The install XML goes to
a temporary folder, so nothing touches the real Task Scheduler.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _schtasks_fixtures import (  # noqa: E402 - import follows the sys.path bootstrap above
    CANNOT_FIND,
    DENIED,
    DISABLED,
    EXE,
    OK,
    QUERY,
    READY,
    RUNNING,
    TASK,
    FakeSchtasks,
)
import schtasks_agent  # noqa: E402 - same bootstrap
from schtasks_agent import (  # noqa: E402 - same bootstrap
    DEFAULT_DEADLINE_S,
    POLL_S,
    SCHTASKS_TIMEOUT_S,
    SchtasksError,
    TaskReading,
    TaskState,
    install_task,
    read_task,
    uninstall_task,
    wait_for,
)

_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")
_XML = '<?xml version="1.0" encoding="UTF-16"?><Task/>'
_DELETE = [EXE, "/Delete", "/TN", TASK, "/F"]


class ReadTaskTest(unittest.TestCase):
    """One bounded ``/Query``, read as a TaskReading; it never raises for a bad answer."""

    def test_a_listed_task_reads_its_status_under_the_timeout(self) -> None:
        fake = FakeSchtasks(self).expect_queries(READY)
        self.assertEqual(read_task(fake.ctl(), TASK), TaskReading(TaskState.READY, ""))
        self.assertEqual(fake.timeouts, [SCHTASKS_TIMEOUT_S])

    def test_a_timeout_is_unknown(self) -> None:
        fake = FakeSchtasks(self).expect_queries(
            subprocess.TimeoutExpired(QUERY, SCHTASKS_TIMEOUT_S)
        )
        reading = read_task(fake.ctl(), TASK)
        self.assertIs(reading.state, TaskState.UNKNOWN)
        self.assertIn("timed out", reading.why)

    def test_a_timeout_names_the_bound_that_ran_out(self) -> None:
        # A caller's runner may bound a call shorter than this module asks for.
        fake = FakeSchtasks(self).expect_queries(subprocess.TimeoutExpired(QUERY, 10.0))
        self.assertEqual(read_task(fake.ctl(), TASK).why, "timed out after 10 s")

    def test_a_schtasks_that_cannot_run_is_unknown(self) -> None:
        fake = FakeSchtasks(self).expect_queries(FileNotFoundError("no schtasks"))
        reading = read_task(fake.ctl(), TASK)
        self.assertIs(reading.state, TaskState.UNKNOWN)
        self.assertIn("could not run: no schtasks", reading.why)


class WaitForTest(unittest.TestCase):
    """Poll until a wanted state; every other reading keeps polling until the deadline."""

    def test_returns_the_wanted_state_it_read(self) -> None:
        fake = FakeSchtasks(self).expect_queries(CANNOT_FIND, RUNNING)
        state = wait_for(
            fake.ctl(), TASK, frozenset({TaskState.READY, TaskState.RUNNING})
        )
        self.assertIs(state, TaskState.RUNNING)
        self.assertEqual(fake.sleeps, [POLL_S])

    def test_an_unknown_reading_keeps_polling(self) -> None:
        fake = FakeSchtasks(self).expect_queries(DENIED, DENIED, READY)
        self.assertIs(
            wait_for(fake.ctl(), TASK, frozenset({TaskState.READY})), TaskState.READY
        )
        fake.assert_done()

    def test_the_deadline_names_attempts_and_the_last_reading(self) -> None:
        fake = FakeSchtasks(self).expect_queries(*[READY] * 4)
        with self.assertRaises(SchtasksError) as caught:
            wait_for(fake.ctl(), TASK, frozenset({TaskState.ABSENT}), deadline_s=1.5)
        message = str(caught.exception)
        self.assertIn(TASK, message)
        self.assertIn("absent", message)
        self.assertIn("4 attempts", message)
        self.assertIn("last read ready", message)

    def test_an_unknown_last_reading_explains_the_error(self) -> None:
        fake = FakeSchtasks(self).expect_queries(DENIED, DENIED)
        with self.assertRaisesRegex(SchtasksError, "unknown \\(exit 1: ERROR: Access"):
            wait_for(fake.ctl(), TASK, frozenset({TaskState.READY}), deadline_s=0.5)

    def test_an_unwaitable_set_is_refused_before_any_read(self) -> None:
        fake = FakeSchtasks(self)
        for wanted in (frozenset(), frozenset({TaskState.READY, TaskState.UNKNOWN})):
            with self.subTest(wanted=wanted):
                with self.assertRaises(ValueError):
                    wait_for(fake.ctl(), TASK, wanted)
        self.assertEqual(fake.calls, [])


class InstallTest(unittest.TestCase):
    """Write the XML as UTF-16, ``/Create`` it, and confirm it registered by reading back."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.xml_path = Path(tmp.name) / "new folder" / "task.xml"
        self.create = [EXE, "/Create", "/TN", TASK, "/XML", str(self.xml_path), "/F"]

    def _install(
        self, fake: FakeSchtasks, deadline_s: float = DEFAULT_DEADLINE_S
    ) -> None:
        install_task(
            fake.ctl(),
            task_name=TASK,
            xml=_XML,
            xml_path=self.xml_path,
            deadline_s=deadline_s,
        )

    def test_writes_utf16_xml_with_a_bom_before_create(self) -> None:
        fake = FakeSchtasks(self).expect(self.create, OK).expect_queries(READY)
        seen: list[bytes] = []
        fake.before_each = lambda: seen.append(self.xml_path.read_bytes())
        self._install(fake)
        self.assertTrue(seen[0].startswith(_UTF16_BOMS))
        self.assertEqual(seen[0].decode("utf-16"), _XML)
        fake.assert_done()

    def test_confirms_after_two_polls(self) -> None:
        fake = FakeSchtasks(self).expect(self.create, OK)
        fake.expect_queries(CANNOT_FIND, READY)
        self._install(fake)
        self.assertEqual(fake.sleeps, [POLL_S])
        fake.assert_done()

    def test_a_disabled_registration_counts_as_installed(self) -> None:
        # The XML's own Settings/Enabled decides whether the task starts enabled, so a
        # task the caller registers disabled is still installed.
        fake = FakeSchtasks(self).expect(self.create, OK).expect_queries(DISABLED)
        self._install(fake)
        fake.assert_done()

    def test_create_exiting_zero_but_never_registered_raises_naming_attempts(
        self,
    ) -> None:
        fake = FakeSchtasks(self).expect(self.create, OK)
        fake.expect_queries(*[CANNOT_FIND] * 3)
        with self.assertRaisesRegex(SchtasksError, "3 attempts.*last read absent"):
            self._install(fake, deadline_s=1.0)
        fake.assert_done()

    def test_a_failed_create_raises_without_a_read_back(self) -> None:
        # A replace that fails leaves the old registration answering the read-back, so
        # only /Create's own exit can say the new XML never landed.
        fake = FakeSchtasks(self).expect(self.create, DENIED)
        with self.assertRaisesRegex(SchtasksError, "/Create exited 1: ERROR: Access"):
            self._install(fake)
        fake.assert_done()
        self.assertTrue(self.xml_path.is_file())

    def test_a_timed_out_create_raises_without_a_read_back(self) -> None:
        fake = FakeSchtasks(self).expect(
            self.create, subprocess.TimeoutExpired(self.create, SCHTASKS_TIMEOUT_S)
        )
        with self.assertRaisesRegex(SchtasksError, "/Create timed out"):
            self._install(fake)
        fake.assert_done()

    def test_a_schtasks_that_cannot_run_raises_a_schtasks_error(self) -> None:
        fake = FakeSchtasks(self).expect(self.create, PermissionError("blocked"))
        with self.assertRaisesRegex(SchtasksError, "could not run schtasks /Create"):
            self._install(fake)

    def test_install_rejects_relative_or_symlink_xml_path_and_lone_surrogate(
        self,
    ) -> None:
        fake = FakeSchtasks(self)
        with self.assertRaises(ValueError):
            install_task(
                fake.ctl(),
                task_name=TASK,
                xml=_XML,
                xml_path=Path("relative.xml"),
            )
        with self.assertRaises(ValueError):
            install_task(
                fake.ctl(),
                task_name=TASK,
                xml="\ud800",
                xml_path=self.xml_path,
            )
        with tempfile.TemporaryDirectory() as tmp:
            real_dir = Path(tmp) / "real"
            real_dir.mkdir()
            link_dir = Path(tmp) / "link"
            link_dir.symlink_to(real_dir, target_is_directory=True)
            with self.assertRaises(ValueError):
                install_task(
                    fake.ctl(),
                    task_name=TASK,
                    xml=_XML,
                    xml_path=link_dir / "task.xml",
                )
        self.assertEqual(fake.calls, [])

    def test_install_writes_xml_with_private_mode(self) -> None:
        self.assertEqual(schtasks_agent._XML_MODE, 0o600)

    def test_install_refuses_reparse_point_in_xml_path_or_grandparent_ancestor(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            junction_dir = root / "junction"
            nested_xml = junction_dir / "sub" / "task.xml"
            nested_xml.parent.mkdir(parents=True)
            real_lstat = Path.lstat

            def fake_lstat(path: Path) -> object:
                if path == junction_dir:
                    result = mock.MagicMock()
                    result.st_mode = 0o040755
                    result.st_file_attributes = 0x400
                    return result
                return real_lstat(path)

            fake = FakeSchtasks(self)
            with (
                mock.patch.object(Path, "lstat", autospec=True, side_effect=fake_lstat),
                self.assertRaises(ValueError),
            ):
                install_task(
                    fake.ctl(),
                    task_name=TASK,
                    xml=_XML,
                    xml_path=nested_xml,
                )
        self.assertEqual(fake.calls, [])


class UninstallTest(unittest.TestCase):
    """``/Delete`` and confirm absent; the exit only explains a read-back that fails."""

    def _uninstall(
        self, fake: FakeSchtasks, deadline_s: float = DEFAULT_DEADLINE_S
    ) -> None:
        uninstall_task(fake.ctl(), task_name=TASK, deadline_s=deadline_s)

    def test_deletes_and_confirms_absent(self) -> None:
        fake = FakeSchtasks(self).expect(_DELETE, OK)
        fake.expect_queries(READY, CANNOT_FIND)
        self._uninstall(fake)
        fake.assert_done()

    def test_an_already_absent_task_succeeds(self) -> None:
        fake = FakeSchtasks(self).expect(_DELETE, CANNOT_FIND)
        fake.expect_queries(CANNOT_FIND)
        self._uninstall(fake)
        fake.assert_done()

    def test_a_failed_delete_is_named_when_the_task_stays(self) -> None:
        fake = FakeSchtasks(self).expect(_DELETE, DENIED)
        fake.expect_queries(READY, READY)
        with self.assertRaisesRegex(
            SchtasksError, "last read ready; schtasks /Delete exited 1: ERROR: Access"
        ):
            self._uninstall(fake, deadline_s=0.5)

    def test_a_clean_delete_that_never_reads_absent_raises_alone(self) -> None:
        fake = FakeSchtasks(self).expect(_DELETE, OK).expect_queries(READY, READY)
        with self.assertRaises(SchtasksError) as caught:
            self._uninstall(fake, deadline_s=0.5)
        self.assertNotIn("/Delete", str(caught.exception))

    def test_a_timed_out_delete_is_left_to_the_read_back(self) -> None:
        fake = FakeSchtasks(self).expect(
            _DELETE, subprocess.TimeoutExpired(_DELETE, SCHTASKS_TIMEOUT_S)
        )
        fake.expect_queries(CANNOT_FIND)
        self._uninstall(fake)
        fake.assert_done()

    def test_a_timed_out_delete_preserves_timeout_context_on_failed_wait(self) -> None:
        fake = FakeSchtasks(self).expect(
            _DELETE, subprocess.TimeoutExpired(_DELETE, SCHTASKS_TIMEOUT_S)
        )
        fake.expect_queries(READY, READY)
        with self.assertRaisesRegex(SchtasksError, "/Delete timed out"):
            self._uninstall(fake, deadline_s=0.5)

    def test_a_schtasks_that_cannot_run_raises_a_schtasks_error(self) -> None:
        fake = FakeSchtasks(self).expect(_DELETE, FileNotFoundError("gone"))
        with self.assertRaisesRegex(
            SchtasksError, "could not run schtasks /Delete: gone"
        ):
            self._uninstall(fake)


if __name__ == "__main__":
    unittest.main()
