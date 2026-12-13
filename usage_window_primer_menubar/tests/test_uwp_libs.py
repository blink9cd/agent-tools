"""Tests for `uwp_libs`: the bounded library lookup and its failures."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import uwp_libs  # noqa: E402 - after the src/ path insert


class InstallTest(unittest.TestCase):
    """Verify idempotent installation, importability, and bounded failure."""

    def test_a_second_install_adds_nothing(self) -> None:
        uwp_libs.install()
        before = list(sys.path)
        uwp_libs.install()
        self.assertEqual(sys.path, before)

    def test_every_library_is_importable_after_install(self) -> None:
        uwp_libs.install()
        for name in (
            "atomic_write",
            "launchd_agent",
            "mk_layout",
            "help_formatter",
            "stdio_utf8",
        ):
            with self.subTest(name=name):
                __import__(name)

    def test_a_missing_kit_is_an_import_error_naming_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            start = Path(tmp) / "a" / "b" / "c" / "src" / "uwp_libs.py"
            with self.assertRaisesRegex(ImportError, "menubar_kit"):
                uwp_libs.install(start)

    def test_a_missing_kit_changes_nothing(self) -> None:
        before = list(sys.path)
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ImportError):
            uwp_libs.install(Path(tmp) / "x" / "uwp_libs.py")
        self.assertEqual(sys.path, before)


if __name__ == "__main__":
    unittest.main()
