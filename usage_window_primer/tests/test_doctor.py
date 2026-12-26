"""Tests for ``--mode doctor`` preflight checks and report formatting."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
    PRIVATE_DIR_MODE,
    install_config,
    make_seams,
)
from _fakes import RunResult  # noqa: E402 - same bootstrap
from doctor import (  # noqa: E402 - same bootstrap
    STATUS_FAIL,
    STATUS_OK,
    STATUS_WARN,
    collect_doctor_report,
)
from launch_agent import ID_COMMAND, LAUNCHCTL  # noqa: E402 - same bootstrap
from state_dir_guard import effective_uid  # noqa: E402 - same bootstrap
from state_store import (  # noqa: E402 - same bootstrap
    CONFIG_FILENAME,
    EMPTY_STATE,
    STATE_FILENAME,
    load_config,
    save_config,
    save_state,
)
from usage_window_primer import (  # noqa: E402 - same bootstrap
    EXIT_FAILED,
    EXIT_OK,
    EXIT_USAGE,
    main,
)

_OK: RunResult = (0, "state = running\n", "")
_NOT_FOUND: RunResult = (113, "", "Could not find service")


def _loaded_launchd() -> dict[tuple[str, str], list[RunResult]]:
    return {
        (ID_COMMAND, "-u"): [(0, "501\n", "")],
        (LAUNCHCTL, "print"): [_OK],
    }


def _missing_launchd() -> dict[tuple[str, str], list[RunResult]]:
    return {
        (ID_COMMAND, "-u"): [(0, "501\n", "")],
        (LAUNCHCTL, "print"): [_NOT_FOUND],
    }


class DoctorModeTest(unittest.TestCase):
    """CLI ``--mode doctor`` checks prerequisites, permissions, config, state, scheduler, and CLIs."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve()
        self.state_dir = self.home / "state"
        self.bin_dir = self.home / "bin"
        self.bin_dir.mkdir()
        self.claude = self.bin_dir / "claude"
        self.claude.write_bytes(b"#!/bin/sh\n")
        self.claude.chmod(0o755)
        self.agy = self.bin_dir / "agy"
        self.agy.write_bytes(b"#!/bin/sh\n")
        self.agy.chmod(0o755)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_healthy_environment_exits_zero_in_table_and_json_formats(self) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        for fmt in ("table", "json"):
            with self.subTest(fmt=fmt):
                seams, _runner, out, err = make_seams(
                    self.home,
                    _loaded_launchd(),
                    claude=str(self.claude),
                    agy=str(self.agy),
                )
                code = main(
                    [
                        "--mode",
                        "doctor",
                        "--state-dir",
                        str(self.state_dir),
                        "--format",
                        fmt,
                    ],
                    seams=seams,
                )
                self.assertEqual(code, EXIT_OK, err.getvalue())
                text = out.getvalue()
                if fmt == "json":
                    payload = json.loads(text)
                    self.assertEqual(payload["overall"], "ok")
                    self.assertTrue(payload["healthy"])
                    ids = {c["id"] for c in payload["checks"]}
                    self.assertIn("state_dir", ids)
                    self.assertIn("config", ids)
                    self.assertIn("state", ids)
                    self.assertIn("scheduler", ids)
                    self.assertIn("cli_claude", ids)
                    self.assertIn("python", ids)
                else:
                    self.assertIn("OK", text)
                    self.assertIn("state_dir", text)

    def test_missing_config_and_unloaded_scheduler_report_warnings_and_exit_one(
        self,
    ) -> None:
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)
        seams, _runner, out, err = make_seams(
            self.home, _missing_launchd(), claude=str(self.claude)
        )
        code = main(
            [
                "--mode",
                "doctor",
                "--state-dir",
                str(self.state_dir),
                "--format",
                "json",
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_FAILED, err.getvalue())
        payload = json.loads(out.getvalue())
        self.assertFalse(payload["healthy"])
        by_id = {c["id"]: c for c in payload["checks"]}
        self.assertEqual(by_id["config"]["status"], "fail")
        self.assertEqual(by_id["scheduler"]["status"], "warn")
        self.assertIsNotNone(by_id["config"]["fix"])
        self.assertNotIn("--mode", out.getvalue())

    def test_corrupt_config_and_corrupt_state_report_fail(self) -> None:
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)
        (self.state_dir / CONFIG_FILENAME).write_text(
            "{bad json", encoding="utf-8", newline="\n"
        )
        (self.state_dir / STATE_FILENAME).write_text(
            "{bad json", encoding="utf-8", newline="\n"
        )
        seams, _runner, out, _err = make_seams(
            self.home, _loaded_launchd(), claude=str(self.claude)
        )
        code = main(
            [
                "--mode",
                "doctor",
                "--state-dir",
                str(self.state_dir),
                "--format",
                "json",
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_FAILED)
        payload = json.loads(out.getvalue())
        by_id = {c["id"]: c for c in payload["checks"]}
        self.assertEqual(by_id["config"]["status"], "fail")
        self.assertEqual(by_id["state"]["status"], "fail")
        self.assertNotIn("--mode", out.getvalue())

    def test_missing_or_non_executable_cli_binary_reports_fail(self) -> None:
        non_exec = self.bin_dir / "non_exec_claude"
        non_exec.write_bytes(b"#!/bin/sh\n")
        non_exec.chmod(0o644)
        missing = self.bin_dir / "gone_claude"
        for label, path in (("missing", missing), ("non_exec", non_exec)):
            with self.subTest(case=label):
                install_config(
                    self.state_dir, enabled=("claude",), claude_path=str(path)
                )
                seams, _runner, out, _err = make_seams(
                    self.home, _loaded_launchd(), claude=None
                )
                code = main(
                    [
                        "--mode",
                        "doctor",
                        "--state-dir",
                        str(self.state_dir),
                        "--format",
                        "json",
                    ],
                    seams=seams,
                )
                self.assertEqual(code, EXIT_FAILED)
                payload = json.loads(out.getvalue())
                by_id = {c["id"]: c for c in payload["checks"]}
                self.assertEqual(by_id["cli_claude"]["status"], "fail")
                self.assertNotIn("--mode", out.getvalue())

    @unittest.skipUnless(os.name == "posix", "POSIX permissions check")
    def test_unsafe_state_dir_permissions_reports_fail(self) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        self.state_dir.chmod(0o777)
        try:
            seams, _runner, out, _err = make_seams(
                self.home, _loaded_launchd(), claude=str(self.claude)
            )
            code = main(
                [
                    "--mode",
                    "doctor",
                    "--state-dir",
                    str(self.state_dir),
                    "--format",
                    "json",
                ],
                seams=seams,
            )
        finally:
            self.state_dir.chmod(PRIVATE_DIR_MODE)
        self.assertEqual(code, EXIT_FAILED)
        payload = json.loads(out.getvalue())
        by_id = {c["id"]: c for c in payload["checks"]}
        self.assertEqual(by_id["state_dir"]["status"], "fail")

    def test_no_enabled_targets_reports_warn(self) -> None:
        install_config(self.state_dir, enabled=(), claude_path=str(self.claude))
        seams, _runner, out, _err = make_seams(
            self.home, _loaded_launchd(), claude=str(self.claude)
        )
        code = main(
            [
                "--mode",
                "doctor",
                "--state-dir",
                str(self.state_dir),
                "--format",
                "table",
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_FAILED)
        self.assertIn("WARN", out.getvalue())

    def test_format_option_rejected_on_non_doctor_mode(self) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        seams, _runner, _out, err = make_seams(
            self.home, _loaded_launchd(), claude=str(self.claude)
        )
        code = main(
            [
                "--mode",
                "status",
                "--state-dir",
                str(self.state_dir),
                "--format",
                "json",
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("--format", err.getvalue())

    def test_absent_state_dir_and_old_python_version_reported(self) -> None:
        class _FakeBackend:
            label = "launchd agent"

            def describe_state(self) -> str:
                return "loaded"

        report = collect_doctor_report(
            self.home / "nonexistent_state",
            _FakeBackend(),  # type: ignore[arg-type]
            platform="darwin",
            posix=True,
            euid=effective_uid,
            version_info=(3, 11),
        )
        by_id = {c.id: c for c in report.checks}
        self.assertEqual(by_id["python"].status, STATUS_FAIL)
        self.assertEqual(by_id["state_dir"].status, STATUS_WARN)
        self.assertEqual(report.overall, STATUS_FAIL)
        # The menu shows each fix, and sends no one to a terminal.
        self.assertFalse(any("--mode" in (c.fix or "") for c in report.checks))

    def test_valid_state_file_and_edge_case_binaries_checked(self) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        save_state(self.state_dir, EMPTY_STATE)
        seams, _r, out, err = make_seams(
            self.home, _loaded_launchd(), claude=str(self.claude)
        )
        self.assertEqual(
            main(
                [
                    "--mode",
                    "doctor",
                    "--state-dir",
                    str(self.state_dir),
                    "--format",
                    "json",
                ],
                seams=seams,
            ),
            EXIT_OK,
            err.getvalue(),
        )
        payload = json.loads(out.getvalue())
        by_id = {c["id"]: c for c in payload["checks"]}
        self.assertEqual(by_id["state"]["status"], STATUS_OK)
        self.assertEqual(by_id["state"]["detail"], "valid")

        # Missing binary_path, directory binary, and Windows batch shim
        dir_bin = self.home / "dir_claude"
        dir_bin.mkdir()
        shim = self.home / "claude.cmd"
        shim.write_bytes(b"@echo off\r\n")
        for label, bad_path, platform in (
            ("none", None, "darwin"),
            ("dir", str(dir_bin), "darwin"),
            ("shim", str(shim), "win32"),
        ):
            with self.subTest(case=label):
                cfg = load_config(self.state_dir)
                assert cfg is not None
                tcfg = cfg.targets["claude"]
                from dataclasses import replace

                updated = replace(
                    cfg,
                    targets={
                        **cfg.targets,
                        "claude": replace(tcfg, binary_path=bad_path),
                    },
                )
                save_config(self.state_dir, updated)

                class _FakeBackend:
                    label = "launchd agent"

                    def describe_state(self) -> str:
                        return "loaded"

                report = collect_doctor_report(
                    self.state_dir,
                    _FakeBackend(),  # type: ignore[arg-type]
                    platform=platform,
                    posix=(platform != "win32"),
                    euid=effective_uid,
                )
                checks = {c.id: c for c in report.checks}
                self.assertEqual(checks["cli_claude"].status, STATUS_FAIL)

    def test_table_output_prints_fix_lines_when_failing(self) -> None:
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)
        seams, _r, out, _e = make_seams(
            self.home, _missing_launchd(), claude=str(self.claude)
        )
        code = main(
            [
                "--mode",
                "doctor",
                "--state-dir",
                str(self.state_dir),
                "--format",
                "table",
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_FAILED)
        self.assertIn("fix:", out.getvalue())

    def test_scheduler_unknown_and_disabled_and_state_dir_non_dir_or_oserror(
        self,
    ) -> None:
        from unittest import mock

        class _StaticBackend:
            label = "Task Scheduler task"

            def __init__(self, state_text: str) -> None:
                self._state_text = state_text

            def describe_state(self) -> str:
                return self._state_text

        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        unknown_report = collect_doctor_report(
            self.state_dir,
            _StaticBackend("unknown (access denied)"),  # type: ignore[arg-type]
            platform="win32",
            posix=False,
            euid=effective_uid,
        )
        self.assertEqual(
            {c.id: c.status for c in unknown_report.checks}["scheduler"], STATUS_FAIL
        )

        disabled_report = collect_doctor_report(
            self.state_dir,
            _StaticBackend("registered (Disabled)"),  # type: ignore[arg-type]
            platform="win32",
            posix=False,
            euid=effective_uid,
        )
        self.assertEqual(
            {c.id: c.status for c in disabled_report.checks}["scheduler"], STATUS_WARN
        )

        # Non-directory at state_dir (Windows / non-POSIX skips state_dir_problem)
        not_a_dir = self.home / "file_state_dir"
        not_a_dir.write_text("x", encoding="utf-8", newline="\n")
        file_report = collect_doctor_report(
            not_a_dir,
            _StaticBackend("registered (Ready)"),  # type: ignore[arg-type]
            platform="win32",
            posix=False,
            euid=effective_uid,
        )
        self.assertEqual(
            {c.id: c.status for c in file_report.checks}["state_dir"], STATUS_FAIL
        )

        # OSError from stat on state_dir
        with mock.patch.object(Path, "stat", side_effect=PermissionError("denied")):
            err_report = collect_doctor_report(
                self.state_dir,
                _StaticBackend("registered (Ready)"),  # type: ignore[arg-type]
                platform="win32",
                posix=False,
                euid=effective_uid,
            )
        self.assertEqual(
            {c.id: c.status for c in err_report.checks}["state_dir"], STATUS_FAIL
        )

    def test_gui_surfaced_messages_avoid_cli_only_instructions(self) -> None:
        import io
        from dataclasses import replace

        from install_checks import (
            batch_shim_problem,
            locate_cli,
            store_alias_problem,
        )
        from target_config_ops import refuse_invalid_targets

        alias_msg = store_alias_problem(r"C:\fake\WindowsApps\claude.exe", 0)
        shim_msg = batch_shim_problem(r"C:\fake\claude.cmd", "win32")
        assert alias_msg is not None and shim_msg is not None
        for msg in (alias_msg, shim_msg):
            self.assertNotIn("run install again", msg)
            self.assertIn("Primer Settings", msg)

        with self.assertRaises(ValueError) as caught:
            locate_cli("agy", env={})
        self.assertNotIn("run install from a shell", str(caught.exception))
        self.assertIn("Primer Settings", str(caught.exception))

        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        cfg = load_config(self.state_dir)
        assert cfg is not None
        no_bin = replace(
            cfg,
            targets={
                **cfg.targets,
                "claude": replace(cfg.targets["claude"], binary_path=None),
            },
        )
        err = io.StringIO()
        self.assertTrue(
            refuse_invalid_targets(no_bin, ("claude",), platform="darwin", err=err)
        )
        self.assertNotIn("--mode install", err.getvalue())
        self.assertNotIn("--mode set-target", err.getvalue())
        self.assertIn("Primer Settings", err.getvalue())


if __name__ == "__main__":
    unittest.main()
