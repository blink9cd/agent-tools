"""CLI `--mode set-target` and multi-target `--mode install --enable` tests."""

from __future__ import annotations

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
from launch_agent import ID_COMMAND, LAUNCHCTL  # noqa: E402 - same bootstrap
from state_store import (  # noqa: E402 - same bootstrap
    DEFAULT_MODELS,
    load_config,
    save_config,
)
from status_html import STATUS_HTML_FILENAME  # noqa: E402 - same bootstrap
from tick_lock import LOCK_FILENAME, tick_lock  # noqa: E402 - same bootstrap
from tick_mode import EXIT_SKIPPED  # noqa: E402 - same bootstrap
from usage_window_primer import EXIT_OK, EXIT_USAGE, main  # noqa: E402 - same bootstrap

_OK: RunResult = (0, "", "")
_NOT_FOUND: RunResult = (113, "", "Could not find service")


def _launchd_answers() -> dict[tuple[str, str], list[RunResult]]:
    return {
        (ID_COMMAND, "-u"): [(0, "501\n", "")],
        (LAUNCHCTL, "bootout"): [_OK],
        (LAUNCHCTL, "enable"): [_OK],
        (LAUNCHCTL, "bootstrap"): [_OK],
        (LAUNCHCTL, "print"): [_NOT_FOUND, _OK],
    }


class MultiTargetInstallAndSetTargetTest(unittest.TestCase):
    """`--mode install --enable` and `--mode set-target` validation and side effects."""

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

    def test_install_enable_multiple_targets_records_binaries_models_and_floor(
        self,
    ) -> None:
        seams, _runner, _out, err = make_seams(
            self.home,
            _launchd_answers(),
            claude=str(self.claude),
            agy=str(self.agy),
        )
        argv = [
            "--mode",
            "install",
            "--state-dir",
            str(self.state_dir),
            "--enable",
            "claude",
            "--enable",
            "agy_gemini",
            "--enable",
            "agy_3p",
            "--weekly-floor",
            "0.2",
        ]
        code = main(argv, seams=seams)
        self.assertEqual(code, EXIT_OK, err.getvalue())
        cfg = load_config(self.state_dir)
        assert cfg is not None
        self.assertTrue(cfg.targets["claude"].enabled)
        self.assertEqual(cfg.targets["claude"].binary_path, str(self.claude))
        self.assertEqual(cfg.targets["claude"].model, DEFAULT_MODELS["claude"])
        self.assertTrue(cfg.targets["agy_gemini"].enabled)
        self.assertEqual(cfg.targets["agy_gemini"].binary_path, str(self.agy))
        self.assertEqual(cfg.targets["agy_gemini"].model, DEFAULT_MODELS["agy_gemini"])
        self.assertEqual(cfg.targets["agy_gemini"].weekly_floor, 0.2)
        self.assertTrue(cfg.targets["agy_3p"].enabled)
        self.assertEqual(cfg.targets["agy_3p"].binary_path, str(self.agy))
        self.assertEqual(cfg.targets["agy_3p"].model, DEFAULT_MODELS["agy_3p"])

    def test_install_rejects_invalid_weekly_floor(self) -> None:
        seams, runner, _out, err = make_seams(
            self.home, {}, claude=str(self.claude), agy=str(self.agy)
        )
        code = main(
            [
                "--mode",
                "install",
                "--state-dir",
                str(self.state_dir),
                "--weekly-floor",
                "1.5",
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("--weekly-floor", err.getvalue())
        self.assertEqual(runner.calls, [])

    def test_set_target_on_validates_agy_updates_config_and_renders_without_launchctl(
        self,
    ) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        seams, runner, out, err = make_seams(
            self.home, {}, claude=str(self.claude), agy=str(self.agy)
        )
        code = main(
            [
                "--mode",
                "set-target",
                "--state-dir",
                str(self.state_dir),
                "--target",
                "agy_gemini",
                "--state",
                "on",
                "--model",
                "gemini-4-hydrogen-high",
                "--weekly-floor",
                "0.15",
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_OK, err.getvalue())
        self.assertEqual(runner.calls, [])
        cfg = load_config(self.state_dir)
        assert cfg is not None
        gem = cfg.targets["agy_gemini"]
        self.assertTrue(gem.enabled)
        self.assertEqual(gem.binary_path, str(self.agy))
        self.assertEqual(gem.model, "gemini-4-hydrogen-high")
        self.assertEqual(gem.weekly_floor, 0.15)
        self.assertTrue((self.state_dir / STATUS_HTML_FILENAME).is_file())
        self.assertIn("agy_gemini", out.getvalue())

    def test_set_target_off_does_not_require_binary_on_path(self) -> None:
        install_config(
            self.state_dir,
            enabled=("claude", "agy_gemini"),
            claude_path=str(self.claude),
            agy_path=str(self.agy),
        )
        seams, runner, _out, err = make_seams(
            self.home, {}, claude=str(self.claude), agy=None
        )
        code = main(
            [
                "--mode",
                "set-target",
                "--state-dir",
                str(self.state_dir),
                "--target",
                "agy_gemini",
                "--state",
                "off",
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_OK, err.getvalue())
        self.assertEqual(runner.calls, [])
        cfg = load_config(self.state_dir)
        assert cfg is not None
        self.assertFalse(cfg.targets["agy_gemini"].enabled)

    def test_set_target_validation_errors_exit_2(self) -> None:
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)
        # Missing config.json
        seams, _r, _o, err = make_seams(self.home, {}, agy=str(self.agy))
        self.assertEqual(
            main(
                [
                    "--mode",
                    "set-target",
                    "--state-dir",
                    str(self.state_dir),
                    "--target",
                    "agy_gemini",
                    "--state",
                    "on",
                ],
                seams=seams,
            ),
            EXIT_USAGE,
        )
        self.assertIn("Reset Settings or Install", err.getvalue())

        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        cases: list[tuple[str, list[str], str | None]] = [
            ("missing --target", ["--state", "on"], str(self.agy)),
            (
                "multiple --target",
                ["--target", "claude", "--target", "agy_gemini", "--state", "on"],
                str(self.agy),
            ),
            ("missing --state", ["--target", "agy_gemini"], str(self.agy)),
            (
                "missing agy binary when turning on",
                ["--target", "agy_gemini", "--state", "on"],
                None,
            ),
            (
                "invalid --weekly-floor",
                ["--target", "agy_gemini", "--state", "on", "--weekly-floor", "-0.1"],
                str(self.agy),
            ),
            (
                "invalid --model",
                ["--target", "agy_gemini", "--state", "on", "--model", "bad\x1bmodel"],
                str(self.agy),
            ),
        ]
        for label, extra, agy_bin in cases:
            with self.subTest(case=label):
                seams2, _r2, _o2, err2 = make_seams(
                    self.home, {}, claude=str(self.claude), agy=agy_bin
                )
                code = main(
                    [
                        "--mode",
                        "set-target",
                        "--state-dir",
                        str(self.state_dir),
                        *extra,
                    ],
                    seams=seams2,
                )
                self.assertEqual(code, EXIT_USAGE, err2.getvalue())
                self.assertIn("ERROR:", err2.getvalue())

    @unittest.skipUnless(
        os.name == "posix",
        "needs POSIX mode bits; the state-dir guard skips a non-POSIX host",
    )
    def test_set_target_refuses_unsafe_state_dir(self) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        self.state_dir.chmod(0o777)
        try:
            seams, runner, _out, err = make_seams(
                self.home, {}, claude=str(self.claude), agy=str(self.agy)
            )
            code = main(
                [
                    "--mode",
                    "set-target",
                    "--state-dir",
                    str(self.state_dir),
                    "--target",
                    "agy_gemini",
                    "--state",
                    "on",
                ],
                seams=seams,
            )
        finally:
            self.state_dir.chmod(PRIVATE_DIR_MODE)
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("writable by other users", err.getvalue())
        self.assertEqual(runner.calls, [])

    def test_set_target_on_falls_back_to_existing_binary_path_under_minimal_path(
        self,
    ) -> None:
        install_config(
            self.state_dir,
            enabled=("claude", "agy_gemini"),
            claude_path=str(self.claude),
            agy_path=str(self.agy),
        )
        # Turn agy_gemini off first (keeps existing.binary_path saved in config.json).
        seams_off, _r0, _o0, err0 = make_seams(
            self.home, {}, claude=str(self.claude), agy=None
        )
        self.assertEqual(
            main(
                [
                    "--mode",
                    "set-target",
                    "--state-dir",
                    str(self.state_dir),
                    "--target",
                    "agy_gemini",
                    "--state",
                    "off",
                ],
                seams=seams_off,
            ),
            EXIT_OK,
            err0.getvalue(),
        )
        # Turning back on under launchd's minimal PATH=/usr/bin:/bin (agy not on PATH).
        seams_on, _r1, _o1, err1 = make_seams(
            self.home,
            {},
            claude=None,
            agy=None,
            environ={"PATH": "/usr/bin:/bin"},
        )
        code = main(
            [
                "--mode",
                "set-target",
                "--state-dir",
                str(self.state_dir),
                "--target",
                "agy_gemini",
                "--state",
                "on",
            ],
            seams=seams_on,
        )
        self.assertEqual(code, EXIT_OK, err1.getvalue())
        cfg = load_config(self.state_dir)
        assert cfg is not None
        self.assertTrue(cfg.targets["agy_gemini"].enabled)
        self.assertEqual(cfg.targets["agy_gemini"].binary_path, str(self.agy))

    def test_set_target_on_falls_back_to_sibling_agy_binary_path_under_minimal_path(
        self,
    ) -> None:
        install_config(
            self.state_dir,
            enabled=("claude", "agy_3p"),
            claude_path=str(self.claude),
            agy_path=str(self.agy),
        )
        cfg = load_config(self.state_dir)
        assert cfg is not None
        self.assertIsNone(cfg.targets["agy_gemini"].binary_path)
        seams, _r, _o, err = make_seams(
            self.home,
            {},
            claude=None,
            agy=None,
            environ={"PATH": "/usr/bin:/bin"},
        )
        code = main(
            [
                "--mode",
                "set-target",
                "--state-dir",
                str(self.state_dir),
                "--target",
                "agy_gemini",
                "--state",
                "on",
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_OK, err.getvalue())
        updated = load_config(self.state_dir)
        assert updated is not None
        self.assertTrue(updated.targets["agy_gemini"].enabled)
        self.assertEqual(updated.targets["agy_gemini"].binary_path, str(self.agy))

    def test_set_target_on_fails_when_saved_path_is_gone_or_invalid(self) -> None:
        alias = self.home / "WindowsApps" / "agy.exe"
        alias.parent.mkdir()
        alias.write_bytes(b"")
        shim = self.home / "agy.cmd"
        shim.write_bytes(b"@echo off\r\n")
        a_dir = self.home / "not_a_file"
        a_dir.mkdir()
        gone = self.home / "deleted_agy"

        for label, bad_path, platform in (
            ("gone", str(gone), "darwin"),
            ("directory", str(a_dir), "darwin"),
            ("store alias", str(alias), "win32"),
            ("batch shim", str(shim), "win32"),
        ):
            with self.subTest(case=label):
                install_config(
                    self.state_dir,
                    enabled=("claude", "agy_3p"),
                    claude_path=str(self.claude),
                    agy_path=bad_path,
                )
                cfg = load_config(self.state_dir)
                assert cfg is not None
                save_config(self.state_dir, cfg)
                seams, _r, _o, err = make_seams(
                    self.home,
                    {},
                    claude=None,
                    agy=None,
                    platform=platform,
                    environ={"PATH": "/usr/bin:/bin"},
                )
                code = main(
                    [
                        "--mode",
                        "set-target",
                        "--state-dir",
                        str(self.state_dir),
                        "--target",
                        "agy_gemini",
                        "--state",
                        "on",
                    ],
                    seams=seams,
                )
                self.assertEqual(code, EXIT_USAGE, err.getvalue())
                self.assertIn("agy is not on PATH", err.getvalue())

    def test_set_target_skips_without_mutating_config_while_tick_lock_is_held(
        self,
    ) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        seams, _runner, out, err = make_seams(
            self.home, {}, claude=str(self.claude), agy=str(self.agy)
        )
        with tick_lock(self.state_dir) as free:
            self.assertTrue(free)
            code = main(
                [
                    "--mode",
                    "set-target",
                    "--state-dir",
                    str(self.state_dir),
                    "--target",
                    "agy_gemini",
                    "--state",
                    "on",
                ],
                seams=seams,
            )
        self.assertEqual(code, EXIT_SKIPPED, err.getvalue())
        self.assertIn("Another tick is still running", out.getvalue())
        cfg = load_config(self.state_dir)
        assert cfg is not None
        self.assertFalse(cfg.targets["agy_gemini"].enabled)

    def test_set_target_fails_when_tick_lock_cannot_be_opened(self) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        (self.state_dir / LOCK_FILENAME).mkdir()
        seams, _runner, _out, err = make_seams(
            self.home, {}, claude=str(self.claude), agy=str(self.agy)
        )
        code = main(
            [
                "--mode",
                "set-target",
                "--state-dir",
                str(self.state_dir),
                "--target",
                "agy_gemini",
                "--state",
                "on",
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn(f"ERROR: cannot lock {LOCK_FILENAME}", err.getvalue())


if __name__ == "__main__":
    unittest.main()
