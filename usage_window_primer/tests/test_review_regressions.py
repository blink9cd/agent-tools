"""Regression tests for Round 1 review fixes in ``usage_window_primer``."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT))
sys.path.insert(0, str(_TOOL_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
    FAKE_CLAUDE,
    PRIVATE_DIR_MODE,
    install_config,
    make_seams,
)
from _fakes import (  # noqa: E402 - same bootstrap
    RESET_AT,
    RESET_EPOCH,
    SUCCESS_RESULT,
    allow_notifications,
    rate_limit_line,
    stream,
)
from atomic_io import ReadRefused  # noqa: E402 - same bootstrap
import awake_since  # noqa: E402 - same bootstrap
import state_aside  # noqa: E402 - same bootstrap
from state_dir_guard import (  # noqa: E402 - same bootstrap
    ensure_private_dir,
    state_dir_problem,
)
from state_store import CONFIG_FILENAME, load_config, load_state  # noqa: E402 - same bootstrap
from tick_lock import tick_lock  # noqa: E402 - same bootstrap
from usage_window_primer import (  # noqa: E402 - same bootstrap
    EXIT_FAILED,
    EXIT_OK,
    EXIT_SKIPPED,
    EXIT_USAGE,
    main,
)


class ReviewRegressionsTest(unittest.TestCase):
    """Verify install locking, saved-binary preference, nofollow ping reads, and persist isolation."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve()
        self.state_dir = self.home / "state"
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)
        self.bin_dir = self.home / "bin"
        self.bin_dir.mkdir()
        self.custom_claude = self.bin_dir / "custom_claude"
        self.custom_claude.write_bytes(b"#!/bin/sh\n")
        self.custom_claude.chmod(0o755)
        self.path_claude = self.bin_dir / "path_claude"
        self.path_claude.write_bytes(b"#!/bin/sh\n")
        self.path_claude.chmod(0o755)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_execute_install_skips_when_tick_lock_is_held(self) -> None:
        seams, _runner, out, _err = make_seams(
            self.home, {}, claude=str(self.path_claude)
        )
        with tick_lock(self.state_dir) as held:
            self.assertTrue(held)
            code = main(
                ["--mode", "install", "--state-dir", str(self.state_dir)],
                seams=seams,
            )
        self.assertEqual(code, EXIT_SKIPPED)
        self.assertIn("Another tick is still running", out.getvalue())

    def test_set_config_and_set_target_preserve_valid_saved_binary_path(self) -> None:
        install_config(
            self.state_dir,
            enabled=("claude",),
            claude_path=str(self.custom_claude),
        )
        seams, _runner, _out, err = make_seams(
            self.home, {}, claude=str(self.path_claude)
        )
        code = main(
            [
                "--mode",
                "set-config",
                "--state-dir",
                str(self.state_dir),
                "--config-json",
                json.dumps({"targets": {"claude": {"weekly_floor": 0.2}}}),
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_OK, err.getvalue())
        cfg = load_config(self.state_dir)
        assert cfg is not None
        self.assertEqual(cfg.targets["claude"].binary_path, str(self.custom_claude))

        seams2, _r2, _o2, err2 = make_seams(self.home, {}, claude=str(self.path_claude))
        code2 = main(
            [
                "--mode",
                "set-target",
                "--state-dir",
                str(self.state_dir),
                "--target",
                "claude",
                "--state",
                "on",
            ],
            seams=seams2,
        )
        self.assertEqual(code2, EXIT_OK, err2.getvalue())
        cfg2 = load_config(self.state_dir)
        assert cfg2 is not None
        self.assertEqual(cfg2.targets["claude"].binary_path, str(self.custom_claude))

    def test_read_ping_output_file_refuses_oversized_file(self) -> None:
        install_config(self.state_dir)
        recorded = self.home / "oversized.jsonl"
        recorded.write_text("x", encoding="utf-8", newline="\n")
        seams, _runner, _out, err = make_seams(self.home, {})
        with mock.patch(
            "target_config_ops.read_bytes_nofollow",
            side_effect=ReadRefused("too large", reason=ReadRefused.REASON_TOO_LARGE),
        ):
            code = main(
                [
                    "--mode",
                    "tick",
                    "--state-dir",
                    str(self.state_dir),
                    "--ping-output-file",
                    str(recorded),
                ],
                seams=seams,
            )
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("--ping-output-file", err.getvalue())
        self.assertIn("too large", err.getvalue())

    def test_read_ping_output_file_permission_error_exits_2(self) -> None:
        install_config(self.state_dir)
        recorded = self.home / "denied.jsonl"
        recorded.write_text("x", encoding="utf-8", newline="\n")
        seams, _runner, _out, err = make_seams(self.home, {})
        with mock.patch(
            "target_config_ops.read_bytes_nofollow",
            side_effect=PermissionError(13, "denied"),
        ):
            code = main(
                [
                    "--mode",
                    "tick",
                    "--state-dir",
                    str(self.state_dir),
                    "--ping-output-file",
                    str(recorded),
                ],
                seams=seams,
            )
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("--ping-output-file", err.getvalue())

    def test_persist_isolates_log_and_html_errors_and_still_notifies_and_reads_usage(
        self,
    ) -> None:
        install_config(
            self.state_dir,
            enabled=("claude",),
            show_usage=("claude",),
            claude_path=FAKE_CLAUDE,
        )
        allow_notifications(self.state_dir)
        ping_ok = (
            0,
            stream(rate_limit_line("allowed", RESET_EPOCH), SUCCESS_RESULT),
            "",
        )
        answers = {
            (FAKE_CLAUDE, "-p"): [ping_ok],
            (FAKE_CLAUDE, "auth"): [(0, '{"loggedIn": true}', "")],
            (FAKE_CLAUDE, "/usage"): [(0, "", "")],
        }
        seams, runner, _out, err = make_seams(self.home, answers)
        with (
            mock.patch(
                "tick_runner.append_log",
                side_effect=ReadRefused(
                    "log is a symlink", reason=ReadRefused.REASON_LINK
                ),
            ),
            mock.patch(
                "tick_runner.write_status_html",
                side_effect=OSError("disk full"),
            ),
        ):
            code = main(
                ["--mode", "tick", "--state-dir", str(self.state_dir)],
                seams=seams,
            )
        self.assertEqual(code, EXIT_FAILED)
        self.assertIn("could not append log", err.getvalue())
        self.assertIn("could not write status page", err.getvalue())
        # State was persisted and Claude usage read still ran despite log/HTML failure.
        state = load_state(self.state_dir)
        self.assertEqual(state.targets["claude"].window_ends_at, RESET_AT)
        self.assertTrue(
            any("/usage" in call.argv for call in runner.calls),
            runner.calls,
        )

    def test_replace_config_retries_on_link_exists(self) -> None:
        (self.state_dir / CONFIG_FILENAME).write_text(
            "{bad", encoding="utf-8", newline="\n"
        )
        seams, _runner, out, err = make_seams(self.home, {})
        attempts = 0

        def fake_link(src: Path, dst: Path, *, follow_symlinks: bool = True) -> None:
            nonlocal attempts
            del follow_symlinks
            attempts += 1
            if attempts == 1:
                raise FileExistsError(17, "exists")
            Path(dst).write_bytes(Path(src).read_bytes())

        with mock.patch.object(state_aside.os, "link", side_effect=fake_link):
            code = main(
                ["--mode", "reset-config", "--state-dir", str(self.state_dir)],
                seams=seams,
            )
        self.assertEqual(code, EXIT_OK, err.getvalue())
        self.assertGreaterEqual(attempts, 2)
        self.assertIn("-2.json", out.getvalue())

        # When writing defaults fails after link succeeds, the backup is unlinked.
        (self.state_dir / CONFIG_FILENAME).write_text(
            "{bad2", encoding="utf-8", newline="\n"
        )
        seams2, _r2, _o2, err2 = make_seams(self.home, {})
        with (
            mock.patch.object(state_aside.os, "link", side_effect=fake_link),
            mock.patch.object(
                state_aside, "save_config", side_effect=OSError("disk full")
            ),
        ):
            code2 = main(
                ["--mode", "reset-config", "--state-dir", str(self.state_dir)],
                seams=seams2,
            )
        self.assertEqual(code2, EXIT_FAILED)
        self.assertIn("disk full", err2.getvalue())

    def test_cross_platform_guard_and_awake_since_branches(self) -> None:
        with mock.patch.object(
            awake_since, "_kernel_seconds", return_value=1_700_000_000
        ):
            self.assertIsNotNone(awake_since.awake_since("darwin"))

        with mock.patch.object(Path, "mkdir", side_effect=PermissionError("no mkdir")):
            self.assertIn("cannot be created", ensure_private_dir(self.state_dir) or "")

        with mock.patch.object(Path, "lstat", side_effect=PermissionError("no lstat")):
            self.assertIn(
                "cannot be read",
                state_dir_problem(self.state_dir, posix=True, euid=lambda: 1000) or "",
            )

        for mode, expected in (
            (0o120777, "symlink"),
            (0o040777, "writable by other users"),
            (0o040700, None),
        ):
            fake_stat = mock.MagicMock(st_mode=mode, st_uid=1000)
            with mock.patch.object(Path, "lstat", return_value=fake_stat):
                found = state_dir_problem(self.state_dir, posix=True, euid=lambda: 1000)
            if expected is None:
                self.assertIsNone(found)
            else:
                self.assertIn(expected, found or "")

        with mock.patch(
            "usage_window_primer.state_dir_problem", return_value="unsafe folder"
        ):
            for argv in (
                ["--mode", "install", "--state-dir", str(self.state_dir)],
                ["--mode", "tick", "--state-dir", str(self.state_dir)],
                ["--mode", "status", "--state-dir", str(self.state_dir)],
                ["--mode", "render-status", "--state-dir", str(self.state_dir)],
                [
                    "--mode",
                    "set-target",
                    "--state-dir",
                    str(self.state_dir),
                    "--target",
                    "claude",
                    "--state",
                    "off",
                ],
                [
                    "--mode",
                    "set-config",
                    "--state-dir",
                    str(self.state_dir),
                    "--poll-minutes",
                    "10",
                ],
                ["--mode", "apply-schedule", "--state-dir", str(self.state_dir)],
                ["--mode", "set-state-aside", "--state-dir", str(self.state_dir)],
                ["--mode", "reset-config", "--state-dir", str(self.state_dir)],
            ):
                seams, _r, _o, err = make_seams(
                    self.home, {}, claude=str(self.path_claude)
                )
                self.assertEqual(main(argv, seams=seams), EXIT_USAGE, argv)
                self.assertIn("unsafe folder", err.getvalue())

        seams_mk, _rmk, _omk, err_mk = make_seams(
            self.home, {}, claude=str(self.path_claude)
        )
        with mock.patch(
            "cli_modes.ensure_private_dir", return_value="cannot create dir"
        ):
            self.assertEqual(
                main(
                    ["--mode", "install", "--state-dir", str(self.state_dir)],
                    seams=seams_mk,
                ),
                EXIT_USAGE,
            )
        self.assertIn("cannot create dir", err_mk.getvalue())

    def test_write_status_html_oserror_is_handled_in_mutating_modes_and_reset_config(
        self,
    ) -> None:
        # reset-config keeps EXIT_OK and warns on stderr when status.html cannot be written.
        (self.state_dir / CONFIG_FILENAME).write_text(
            "{bad", encoding="utf-8", newline="\n"
        )
        seams_reset, _rr, _or, err_reset = make_seams(self.home, {})
        with mock.patch.object(
            state_aside, "write_status_html", side_effect=OSError("disk full")
        ):
            code_reset = main(
                ["--mode", "reset-config", "--state-dir", str(self.state_dir)],
                seams=seams_reset,
            )
        self.assertEqual(code_reset, EXIT_OK)
        self.assertIn(
            "status.html was not drawn again: disk full", err_reset.getvalue()
        )

        # Mutating modes return EXIT_FAILED with a clean error message instead of crashing.
        cases: list[tuple[str, list[str]]] = [
            (
                "set-target",
                [
                    "--mode",
                    "set-target",
                    "--state-dir",
                    str(self.state_dir),
                    "--target",
                    "claude",
                    "--state",
                    "off",
                ],
            ),
            (
                "set-config",
                [
                    "--mode",
                    "set-config",
                    "--state-dir",
                    str(self.state_dir),
                    "--poll-minutes",
                    "10",
                ],
            ),
            (
                "apply-schedule",
                ["--mode", "apply-schedule", "--state-dir", str(self.state_dir)],
            ),
            (
                "install",
                ["--mode", "install", "--state-dir", str(self.state_dir)],
            ),
        ]
        for label, argv in cases:
            with self.subTest(mode=label):
                install_config(
                    self.state_dir,
                    enabled=("claude",),
                    claude_path=str(self.path_claude),
                )
                seams, _r, _o, err = make_seams(
                    self.home, {}, claude=str(self.path_claude)
                )
                with (
                    mock.patch(
                        "cli_modes.write_status_html",
                        side_effect=OSError("status disk full"),
                    ),
                    mock.patch("usage_window_primer._backend") as fake_backend,
                ):
                    fake_backend.return_value.label = "fake scheduler"
                    code = main(argv, seams=seams)
                self.assertEqual(code, EXIT_FAILED)
                self.assertIn(
                    "ERROR: could not write status page: status disk full",
                    err.getvalue(),
                )


if __name__ == "__main__":
    unittest.main()
