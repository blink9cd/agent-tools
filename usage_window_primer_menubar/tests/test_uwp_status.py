"""Tests for `uwp_status`: health checks, settings validation, and legacy detection."""

from __future__ import annotations

import dataclasses
import plistlib
import unittest
from pathlib import Path
from unittest import mock

import _uwp_fixtures as fx
import launchd_agent
import uwp_status


class StatusTest(unittest.TestCase):
    """Verify `gather_status` and `check_settings` across all report outcomes."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)

    def test_healthy_report(self) -> None:
        self.kit.put_app()
        report = uwp_status.gather_status(self.kit.host, self.kit.layout)
        self.assertEqual(report.exit_code, 0, report.reasons)
        self.assertEqual(report.tool, uwp_status.TOOL)
        self.assertIn(("settings", "readable"), report.rows)
        self.assertIn(("primer_script", "present"), report.rows)

    def test_switched_off_returns_off_report(self) -> None:
        self.kit.put_app()
        self.kit.disabled.add(self.kit.layout.launchd_label)
        report = uwp_status.gather_status(self.kit.host, self.kit.layout)
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.rows, (uwp_status.OFF_ROW,))

    def test_not_installed_cannot_judge(self) -> None:
        report = uwp_status.gather_status(self.kit.host, self.kit.layout)
        self.assertEqual(report.exit_code, 2)
        self.assertIn(("agent", "not installed"), report.rows)

    def test_missing_settings_needs_attention(self) -> None:
        self.kit.put_app()
        self.kit.paths.settings_file.unlink()
        report = uwp_status.gather_status(self.kit.host, self.kit.layout)
        self.assertEqual(report.exit_code, 1)
        self.assertIn(("settings", "unreadable"), report.rows)

    def test_non_object_settings_needs_attention(self) -> None:
        self.kit.put_app()
        self.kit.write_settings([1, 2])
        report = uwp_status.gather_status(self.kit.host, self.kit.layout)
        self.assertEqual(report.exit_code, 1)
        self.assertIn(("settings", "unreadable"), report.rows)

    def test_missing_primer_script_in_settings_needs_attention(self) -> None:
        self.kit.put_app()
        self.kit.write_settings(
            {"format": 1, "primer_script": str(self.kit.home / "gone.py")}
        )
        report = uwp_status.gather_status(self.kit.host, self.kit.layout)
        self.assertEqual(report.exit_code, 1)
        self.assertIn(("primer_script", "missing"), report.rows)

    def test_relative_primer_script_in_settings_needs_attention(self) -> None:
        self.kit.put_app()
        self.kit.write_settings({"format": 1, "primer_script": "relative/primer.py"})
        report = uwp_status.gather_status(self.kit.host, self.kit.layout)
        self.assertEqual(report.exit_code, 1)
        self.assertIn(("primer_script", "missing"), report.rows)

    def test_legacy_bundle_in_data_dir_needs_attention(self) -> None:
        self.kit.put_app()
        legacy = self.kit.paths.legacy_bundle
        (legacy / "Contents").mkdir(parents=True)
        (legacy / "Contents" / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": self.kit.layout.bundle_id})
        )
        report = uwp_status.gather_status(self.kit.host, self.kit.layout)
        self.assertEqual(report.exit_code, 1)
        self.assertTrue(
            any(str(legacy) in reason.text for reason in report.reasons),
            report.reasons,
        )

    def test_an_absent_agent_whose_switch_read_was_late_exits_75(self) -> None:
        # Nobody knows whether it is broken or switched off, so it is slow, not a fault.
        self.kit.put_app()
        self.kit.launchd.loaded.clear()
        self.kit.hanging.add("print-disabled")
        report = uwp_status.gather_status(self.kit.host, self.kit.layout)
        self.assertEqual(report.exit_code, launchd_agent.EXIT_TIMED_OUT)

    def test_no_app_dir_skips_legacy_check(self) -> None:
        layout = dataclasses.replace(self.kit.layout, app_dir=None)
        self.kit.layout = layout
        self.kit.paths = layout.paths(self.kit.home)
        self.kit.put_app()
        report = uwp_status.gather_status(self.kit.host, layout)
        self.assertEqual(report.exit_code, 0, report.reasons)

    def test_read_settings_refuses_reparse_oversized_and_recursion(self) -> None:
        self.kit.put_app()
        settings_file = self.kit.paths.settings_file
        reparse = mock.MagicMock()
        reparse.st_mode = 0o100600
        reparse.st_file_attributes = 0x400
        with mock.patch.object(Path, "lstat", return_value=reparse):
            self.assertIsNone(uwp_status._read_settings(settings_file))

        settings_file.write_bytes(b"{" + b" " * (64 * 1024) + b"}")
        self.assertIsNone(uwp_status._read_settings(settings_file))

        self.kit.write_settings({"format": 1})
        with mock.patch.object(
            uwp_status.json, "loads", side_effect=RecursionError("too deep")
        ):
            self.assertIsNone(uwp_status._read_settings(settings_file))


if __name__ == "__main__":
    unittest.main()
