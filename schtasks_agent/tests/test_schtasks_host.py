r"""The host facts: which schtasks.exe runs, who logs on, which pythonw, which task names.

Each is a pure function of what it is handed (an environment mapping, an ``is_file``), so
no test reads the real host. Ported from the usage_window_primer's task_agent suite.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _schtasks_fixtures import EXE, FakeSchtasks  # noqa: E402 - import follows the sys.path bootstrap above
import schtasks_agent  # noqa: E402 - same bootstrap
from schtasks_agent import (  # noqa: E402 - same bootstrap
    SchtasksError,
    end_task,
    install_task,
    logon_user,
    pythonw_beside,
    read_task,
    run_task,
    schtasks_path,
    set_task_enabled,
    uninstall_task,
    wait_for,
)

_PYTHON = "C:\\Example\\Python314\\python.exe"
_PYTHONW = "C:\\Example\\Python314\\pythonw.exe"
_ENVIRON = {"USERDOMAIN": "EXAMPLE", "USERNAME": "user"}


class SchtasksPathTest(unittest.TestCase):
    """schtasks.exe is run from the Windows folder, never looked up on PATH."""

    def test_it_is_under_system_root(self) -> None:
        # Regression (primer): it ran by bare name, so a schtasks earlier on PATH, or one
        # in the working directory, was the one that registered the task.
        environ = {"SYSTEMROOT": "D:\\Example\\Windows"}
        self.assertEqual(
            schtasks_path(environ), "D:\\Example\\Windows\\System32\\schtasks.exe"
        )

    def test_an_unset_or_empty_system_root_falls_back_to_the_default(self) -> None:
        for environ in ({}, {"SYSTEMROOT": ""}):
            with self.subTest(environ=environ):
                self.assertEqual(schtasks_path(environ), EXE)

    def test_a_relative_or_unc_system_root_falls_back_to_the_default(self) -> None:
        # Regression (primer): a relative or UNC SYSTEMROOT would run schtasks.exe from
        # the working directory or a remote share instead of the local Windows folder.
        for bad in (
            ".",
            "relative\\Windows",
            "\\\\server.example\\share\\Windows",
            "C:relative",
            "\\Windows",
            "C:\\Windows\\..\\Evil",
            "C:\\Windows\nEvil",
        ):
            with self.subTest(system_root=bad):
                self.assertEqual(schtasks_path({"SYSTEMROOT": bad}), EXE)

    def test_system_root_lookup_is_case_insensitive(self) -> None:
        self.assertEqual(
            schtasks_path({"OTHER": "1", "SystemRoot": "D:\\Win"}),
            "D:\\Win\\System32\\schtasks.exe",
        )


class LogonUserTest(unittest.TestCase):
    r"""``USERDOMAIN\USERNAME``, the logon trigger's and principal's user."""

    def test_it_joins_domain_and_name(self) -> None:
        self.assertEqual(logon_user(_ENVIRON), "EXAMPLE\\user")

    def test_missing_either_part_raises_naming_it(self) -> None:
        for environ, missing in (
            ({"USERDOMAIN": "EXAMPLE"}, "USERNAME"),
            ({"USERNAME": "user"}, "USERDOMAIN"),
            ({}, "USERDOMAIN, USERNAME"),
        ):
            with self.subTest(environ=environ):
                with self.assertRaisesRegex(SchtasksError, missing):
                    logon_user(environ)

    def test_rejects_control_chars_or_backslash_in_logon_user(self) -> None:
        for bad_env in (
            {"USERDOMAIN": "EX\\AMPLE", "USERNAME": "user"},
            {"USERDOMAIN": "EXAMPLE", "USERNAME": "us\ner"},
            {"USERDOMAIN": "   ", "USERNAME": "user"},
        ):
            with self.subTest(environ=bad_env), self.assertRaises(SchtasksError):
                logon_user(bad_env)


class PythonwBesideTest(unittest.TestCase):
    """``pythonw.exe`` beside an interpreter, so a task never flashes a console."""

    def test_it_returns_the_sibling_after_checking_it(self) -> None:
        seen: list[Path] = []

        def is_file(path: Path) -> bool:
            seen.append(path)
            return True

        self.assertEqual(pythonw_beside(_PYTHON, is_file), _PYTHONW)
        self.assertEqual([str(path) for path in seen], [_PYTHONW])

    def test_a_missing_pythonw_raises_naming_python(self) -> None:
        with self.assertRaisesRegex(SchtasksError, "python\\.exe"):
            pythonw_beside(_PYTHON, lambda _path: False)

    def test_rejects_relative_or_unc_python_path(self) -> None:
        for bad in (
            "python.exe",
            r"\\server\share\python.exe",
            "C:python.exe",
            "C:\\Py\n\\python.exe",
        ):
            with self.subTest(python=bad), self.assertRaises(ValueError):
                pythonw_beside(bad, lambda _path: True)


class TaskNameTest(unittest.TestCase):
    r"""A name outside the ``\Folder\Task`` shape is refused before schtasks sees it.

    ``/TN`` reads the name as a folder tree, so a ``..`` or an empty segment would file
    the task somewhere else, and a name starting ``/`` would read as an option.
    """

    _BAD = (
        "LocalAgents\\Task",
        "\\",
        "\\LocalAgents\\\\Task",
        "\\..\\Task",
        "\\Local Agents\\Task",
        "\\<Agents>\\Task",
        "/Delete",
    )

    def test_every_verb_refuses_a_bad_name_before_running_anything(self) -> None:
        fake = FakeSchtasks(self)
        ctl = fake.ctl()
        verbs = {
            "read_task": lambda name: read_task(ctl, name),
            "wait_for": lambda name: wait_for(ctl, name, frozenset()),
            "install_task": lambda name: install_task(
                ctl, task_name=name, xml="<Task/>", xml_path=Path("unused.xml")
            ),
            "uninstall_task": lambda name: uninstall_task(ctl, task_name=name),
            "set_task_enabled": lambda name: set_task_enabled(
                ctl, task_name=name, enabled=True
            ),
            "run_task": lambda name: run_task(ctl, task_name=name),
            "end_task": lambda name: end_task(ctl, task_name=name),
        }
        for verb, call in verbs.items():
            for name in self._BAD:
                with self.subTest(verb=verb, name=name):
                    with self.assertRaisesRegex(ValueError, "task_name"):
                        call(name)
        self.assertEqual(fake.calls, [])
        self.assertFalse(Path("unused.xml").exists())


class LibrarySearchTest(unittest.TestCase):
    """The bounded upward search for the shared libraries, as launchd_agent's."""

    @staticmethod
    def _plant(folder: Path, name: str) -> Path:
        """Create ``<folder>/<name>/<name>.py`` and return that library folder."""
        library = folder / name
        library.mkdir(parents=True)
        (library / f"{name}.py").write_text("", encoding="utf-8", newline="\n")
        return library

    def test_finds_the_real_neighbor(self) -> None:
        start = Path(schtasks_agent.__file__).resolve()
        found = schtasks_agent._nearest_library("atomic_write", start)
        assert found is not None
        self.assertTrue((found / "atomic_write.py").is_file())

    def test_finds_a_library_beside_its_folder_in_a_flattened_export(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve() / "export"
            library = self._plant(root, "atomic_write")
            start = root / "schtasks_agent" / "schtasks_agent.py"
            self.assertEqual(
                library, schtasks_agent._nearest_library("atomic_write", start)
            )

    def test_probes_only_its_own_folder_and_its_parent(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            utilities = Path(folder).resolve() / "repo" / "utilities"
            library = self._plant(utilities, "atomic_write")
            own = utilities / "schtasks_agent"
            probed: list[Path] = []
            real_is_file = Path.is_file

            def recording_is_file(path: Path) -> bool:
                probed.append(path)
                return real_is_file(path)

            with mock.patch.object(Path, "is_file", recording_is_file):
                found = schtasks_agent._nearest_library(
                    "atomic_write", own / "schtasks_agent.py"
                )
            self.assertEqual(library, found)
            self.assertEqual(
                [
                    own / "atomic_write" / "atomic_write.py",
                    utilities / "atomic_write" / "atomic_write.py",
                ],
                probed,
            )

    def test_never_searches_above_the_folder_holding_its_own(self) -> None:
        # A same-named folder above a clone must never be put on sys.path.
        with tempfile.TemporaryDirectory() as folder:
            above = Path(folder).resolve()
            self._plant(above, "atomic_write")
            start = above / "clone" / "schtasks_agent" / "schtasks_agent.py"
            self.assertIsNone(schtasks_agent._nearest_library("atomic_write", start))


if __name__ == "__main__":
    unittest.main()
