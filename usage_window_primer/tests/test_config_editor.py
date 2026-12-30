"""Tests for ``--mode set-config`` atomic settings updates and validation."""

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
from state_store import load_config  # noqa: E402 - same bootstrap
from status_html import STATUS_HTML_FILENAME  # noqa: E402 - same bootstrap
from tick_lock import tick_lock  # noqa: E402 - same bootstrap
from tick_mode import EXIT_SKIPPED  # noqa: E402 - same bootstrap
from usage_window_primer import EXIT_OK, EXIT_USAGE, main  # noqa: E402 - same bootstrap


class SetConfigModeTest(unittest.TestCase):
    """CLI ``--mode set-config`` updates config.json atomically and validates all fields."""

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

    def _run_set_config(
        self,
        *extra: str,
        claude: str | None = None,
        agy: str | None = None,
    ) -> tuple[int, str, str]:
        seams, _runner, out, err = make_seams(self.home, {}, claude=claude, agy=agy)
        code = main(
            ["--mode", "set-config", "--state-dir", str(self.state_dir), *extra],
            seams=seams,
        )
        return code, out.getvalue(), err.getvalue()

    def test_set_config_json_updates_global_and_targets_atomically(self) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        payload = json.dumps(
            {
                "poll_minutes": 10,
                "start": "2026-09-14T06:00:00+00:00",
                "targets": {
                    "claude": {
                        "enabled": True,
                        "model": "sonnet",
                        "prompt": "Say hello now",
                        "weekly_floor": 0.1,
                    },
                    "agy_gemini": {
                        "enabled": True,
                        "model": "gemini-4-hydrogen-high",
                        "prompt": "Reply with ok",
                        "weekly_floor": 0.25,
                    },
                },
            }
        )
        seams, runner, out, err = make_seams(
            self.home, {}, claude=str(self.claude), agy=str(self.agy)
        )
        code = main(
            [
                "--mode",
                "set-config",
                "--state-dir",
                str(self.state_dir),
                "--config-json",
                payload,
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_OK, err.getvalue())
        self.assertEqual(runner.calls, [])
        cfg = load_config(self.state_dir)
        assert cfg is not None
        self.assertEqual(cfg.poll_minutes, 10)
        self.assertIsNotNone(cfg.start)
        self.assertEqual(cfg.targets["claude"].model, "sonnet")
        self.assertEqual(cfg.targets["claude"].prompt, "Say hello now")
        self.assertEqual(cfg.targets["claude"].weekly_floor, 0.1)
        self.assertTrue(cfg.targets["agy_gemini"].enabled)
        self.assertEqual(cfg.targets["agy_gemini"].binary_path, str(self.agy))
        self.assertEqual(cfg.targets["agy_gemini"].weekly_floor, 0.25)
        self.assertTrue((self.state_dir / STATUS_HTML_FILENAME).is_file())
        self.assertIn("Updated", out.getvalue())

    def test_set_config_named_flags_update_poll_start_and_target(self) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        seams, _r, _o, err = make_seams(
            self.home, {}, claude=str(self.claude), agy=str(self.agy)
        )
        code = main(
            [
                "--mode",
                "set-config",
                "--state-dir",
                str(self.state_dir),
                "--poll-minutes",
                "15",
                "--start",
                "2026-09-14T06:00:00+00:00",
                "--target",
                "claude",
                "--model",
                "opus",
                "--prompt",
                "Reply ok please",
                "--weekly-floor",
                "0.2",
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_OK, err.getvalue())
        cfg = load_config(self.state_dir)
        assert cfg is not None
        self.assertEqual(cfg.poll_minutes, 15)
        self.assertIsNotNone(cfg.start)
        self.assertEqual(cfg.targets["claude"].model, "opus")
        self.assertEqual(cfg.targets["claude"].prompt, "Reply ok please")
        self.assertEqual(cfg.targets["claude"].weekly_floor, 0.2)

        # Clear start with --start clear
        seams2, _r2, _o2, err2 = make_seams(
            self.home, {}, claude=str(self.claude), agy=str(self.agy)
        )
        code2 = main(
            [
                "--mode",
                "set-config",
                "--state-dir",
                str(self.state_dir),
                "--start",
                "clear",
            ],
            seams=seams2,
        )
        self.assertEqual(code2, EXIT_OK, err2.getvalue())
        cfg2 = load_config(self.state_dir)
        assert cfg2 is not None
        self.assertIsNone(cfg2.start)

    def test_set_config_rejects_invalid_inputs_and_preserves_existing_config(
        self,
    ) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        original = load_config(self.state_dir)
        cases: list[tuple[str, list[str]]] = [
            ("no changes", []),
            ("invalid json", ["--config-json", "{bad"]),
            ("non-object json", ["--config-json", "[]"]),
            ("bad poll_minutes", ["--config-json", '{"poll_minutes": 7}']),
            ("bad start", ["--config-json", '{"start": "not-a-date"}']),
            (
                "unknown target",
                ["--config-json", '{"targets": {"unknown": {"enabled": true}}}'],
            ),
            (
                "single-word prompt",
                ["--config-json", '{"targets": {"claude": {"prompt": "oneword"}}}'],
            ),
            (
                "bad weekly_floor",
                ["--config-json", '{"targets": {"claude": {"weekly_floor": 1.2}}}'],
            ),
            (
                "mixing config-json and flags",
                ["--config-json", '{"poll_minutes": 10}', "--poll-minutes", "15"],
            ),
            ("multiple targets", ["--target", "claude", "--target", "agy_gemini"]),
        ]
        for label, extra in cases:
            with self.subTest(case=label):
                seams, _r, _o, err = make_seams(
                    self.home, {}, claude=str(self.claude), agy=str(self.agy)
                )
                code = main(
                    [
                        "--mode",
                        "set-config",
                        "--state-dir",
                        str(self.state_dir),
                        *extra,
                    ],
                    seams=seams,
                )
                self.assertEqual(code, EXIT_USAGE, err.getvalue())
                self.assertIn("ERROR:", err.getvalue())
        self.assertEqual(load_config(self.state_dir), original)

    @unittest.skipUnless(os.name == "posix", "POSIX permissions check")
    def test_set_config_refuses_unsafe_state_dir(self) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        self.state_dir.chmod(0o777)
        try:
            seams, _r, _o, err = make_seams(
                self.home, {}, claude=str(self.claude), agy=str(self.agy)
            )
            code = main(
                [
                    "--mode",
                    "set-config",
                    "--state-dir",
                    str(self.state_dir),
                    "--poll-minutes",
                    "10",
                ],
                seams=seams,
            )
        finally:
            self.state_dir.chmod(PRIVATE_DIR_MODE)
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("ERROR:", err.getvalue())

    def test_config_json_rejected_on_non_set_config_mode(self) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        seams, _r, _o, err = make_seams(self.home, {}, claude=str(self.claude))
        code = main(
            [
                "--mode",
                "status",
                "--state-dir",
                str(self.state_dir),
                "--config-json",
                "{}",
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("--config-json", err.getvalue())

    def test_set_config_missing_config_exits_usage(self) -> None:
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)
        seams, _r, _o, err = make_seams(self.home, {}, claude=str(self.claude))
        code = main(
            [
                "--mode",
                "set-config",
                "--state-dir",
                str(self.state_dir),
                "--poll-minutes",
                "10",
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("Reset Settings or Install", err.getvalue())

    def test_set_config_global_prompt_and_disable_target_and_null_start(self) -> None:
        install_config(
            self.state_dir,
            enabled=("claude", "agy_gemini"),
            claude_path=str(self.claude),
            agy_path=str(self.agy),
        )
        code, _o, err = self._run_set_config(
            "--prompt",
            "Ping all targets",
            claude=str(self.claude),
            agy=str(self.agy),
        )
        self.assertEqual(code, EXIT_OK, err)
        cfg = load_config(self.state_dir)
        assert cfg is not None
        self.assertEqual(cfg.targets["claude"].prompt, "Ping all targets")
        self.assertEqual(cfg.targets["agy_gemini"].prompt, "Ping all targets")

        # Turn off via flags and via JSON null start + disabled target
        code2, _o2, err2 = self._run_set_config(
            "--target", "agy_gemini", "--state", "off", claude=str(self.claude)
        )
        self.assertEqual(code2, EXIT_OK, err2)
        payload = json.dumps({"start": None, "targets": {"claude": {"enabled": False}}})
        code3, _o3, err3 = self._run_set_config(
            "--config-json", payload, claude=str(self.claude)
        )
        self.assertEqual(code3, EXIT_OK, err3)
        cfg3 = load_config(self.state_dir)
        assert cfg3 is not None
        self.assertIsNone(cfg3.start)
        self.assertFalse(cfg3.targets["claude"].enabled)

        # JSON updating only poll_minutes (no targets key)
        code4, _o4, err4 = self._run_set_config(
            "--config-json", '{"poll_minutes": 12}', claude=str(self.claude)
        )
        self.assertEqual(code4, EXIT_OK, err4)
        cfg4 = load_config(self.state_dir)
        assert cfg4 is not None
        self.assertEqual(cfg4.poll_minutes, 12)

    def test_set_config_json_and_flag_type_validation_branches(self) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        bad_payloads = [
            "{}",
            '{"extra": 1}',
            '{"poll_minutes": true}',
            '{"start": 123}',
            '{"targets": []}',
            '{"targets": {"claude": "bad"}}',
            '{"targets": {"claude": {"extra": 1}}}',
            '{"targets": {"claude": {"enabled": "yes"}}}',
            '{"targets": {"claude": {"model": 123}}}',
            '{"targets": {"claude": {"prompt": 123}}}',
        ]
        for raw in bad_payloads:
            with self.subTest(payload=raw):
                seams, _r, _o, err = make_seams(
                    self.home, {}, claude=str(self.claude), agy=str(self.agy)
                )
                code = main(
                    [
                        "--mode",
                        "set-config",
                        "--state-dir",
                        str(self.state_dir),
                        "--config-json",
                        raw,
                    ],
                    seams=seams,
                )
                self.assertEqual(code, EXIT_USAGE, err.getvalue())
                self.assertIn("ERROR:", err.getvalue())

        # Target-only flag without --target
        seams_flag, _rf, _of, err_flag = make_seams(
            self.home, {}, claude=str(self.claude), agy=str(self.agy)
        )
        self.assertEqual(
            main(
                [
                    "--mode",
                    "set-config",
                    "--state-dir",
                    str(self.state_dir),
                    "--model",
                    "sonnet",
                ],
                seams=seams_flag,
            ),
            EXIT_USAGE,
        )
        self.assertIn("require --target", err_flag.getvalue())

    def test_set_config_skips_without_mutating_config_while_tick_lock_is_held(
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
                    "set-config",
                    "--state-dir",
                    str(self.state_dir),
                    "--poll-minutes",
                    "15",
                ],
                seams=seams,
            )
        self.assertEqual(code, EXIT_SKIPPED, err.getvalue())
        self.assertIn("Another tick is still running", out.getvalue())
        cfg = load_config(self.state_dir)
        assert cfg is not None
        self.assertEqual(cfg.poll_minutes, 5)

    def test_set_config_json_reuses_sibling_binary_regardless_of_key_order(
        self,
    ) -> None:
        orders: list[tuple[str, dict[str, dict[str, object]]]] = [
            (
                "gemini-first",
                {
                    "agy_gemini": {"enabled": True, "binary_path": str(self.agy)},
                    "agy_3p": {"enabled": True},
                },
            ),
            (
                "3p-first-sorted-keys",
                {
                    "agy_3p": {"enabled": True},
                    "agy_gemini": {"enabled": True, "binary_path": str(self.agy)},
                },
            ),
        ]
        for label, targets_map in orders:
            with self.subTest(order=label):
                install_config(
                    self.state_dir, enabled=("claude",), claude_path=str(self.claude)
                )
                # agy is absent from PATH; agy_3p must reuse agy_gemini's binary_path.
                seams, _runner, _out, err = make_seams(
                    self.home, {}, claude=str(self.claude), agy=None
                )
                code = main(
                    [
                        "--mode",
                        "set-config",
                        "--state-dir",
                        str(self.state_dir),
                        "--config-json",
                        json.dumps({"targets": targets_map}),
                    ],
                    seams=seams,
                )
                self.assertEqual(code, EXIT_OK, err.getvalue())
                cfg = load_config(self.state_dir)
                assert cfg is not None
                self.assertEqual(cfg.targets["agy_gemini"].binary_path, str(self.agy))
                self.assertEqual(cfg.targets["agy_3p"].binary_path, str(self.agy))
                self.assertTrue(cfg.targets["agy_3p"].enabled)

    def test_set_config_json_null_binary_path_clears_saved_override_on_enabled_target(
        self,
    ) -> None:
        custom_dir = self.home / "custom_bin"
        custom_dir.mkdir()
        custom_claude = custom_dir / "claude"
        custom_claude.write_bytes(b"#!/bin/sh\n")
        custom_claude.chmod(0o755)
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(custom_claude)
        )
        code, _out, err = self._run_set_config(
            "--config-json",
            json.dumps({"targets": {"claude": {"binary_path": None}}}),
            claude=str(self.claude),
        )
        self.assertEqual(code, EXIT_OK, err)
        cfg = load_config(self.state_dir)
        assert cfg is not None
        self.assertEqual(cfg.targets["claude"].binary_path, str(self.claude))


if __name__ == "__main__":
    unittest.main()
