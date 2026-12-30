"""CLI `--mode render-status`, plus `install` and `tick` writing `status.html`."""

from __future__ import annotations

import os
import stat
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
    FIXED_NOW,
    PRIVATE_DIR_MODE,
    install_config,
    make_seams,
    make_state,
)
from _fakes import (  # noqa: E402 - same bootstrap
    RESET_AT,
    RESET_EPOCH,
    SUCCESS_RESULT,
    SYSTEM_INIT,
    rate_limit_line,
    stream,
)
from launch_agent import ID_COMMAND, LAUNCHCTL  # noqa: E402 - same bootstrap
from state_store import (  # noqa: E402 - same bootstrap
    CONFIG_FILENAME,
    STATE_FILENAME,
    TargetState,
    save_state,
)
from status_html import STATUS_HTML_FILENAME  # noqa: E402 - same bootstrap
from usage_window_primer import EXIT_FAILED, EXIT_OK, EXIT_USAGE, main  # noqa: E402 - same bootstrap


class CliRenderStatusAndHooksTest(unittest.TestCase):
    """CLI `--mode render-status`, plus `install` and `tick` writing `status.html`."""

    def test_mode_render_status_writes_status_html_and_exits_0(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            state_dir = Path(tmp) / "state"
            install_config(state_dir)
            save_state(
                state_dir,
                make_state(
                    claude=TargetState(
                        RESET_AT, "server", FIXED_NOW, FIXED_NOW, "ok", 0, None
                    )
                ),
            )
            answers = {
                (ID_COMMAND, "-u"): [(0, "501\n", "")],
                (LAUNCHCTL, "print"): [(0, "state = running\n", "")],
            }
            seams, _runner, out, err = make_seams(home, answers)
            code = main(
                ["--mode", "render-status", "--state-dir", str(state_dir)], seams=seams
            )
            self.assertEqual(code, EXIT_OK, err.getvalue())
            target = state_dir.resolve() / STATUS_HTML_FILENAME
            self.assertEqual(out.getvalue().strip(), str(target))
            self.assertTrue(target.is_file())
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

    def test_mode_render_status_succeeds_without_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            state_dir = Path(tmp) / "state"
            state_dir.mkdir(mode=PRIVATE_DIR_MODE)
            answers = {
                (ID_COMMAND, "-u"): [(0, "501\n", "")],
                (LAUNCHCTL, "print"): [(0, "state = running\n", "")],
            }
            seams, _runner, out, err = make_seams(home, answers)
            code = main(
                ["--mode", "render-status", "--state-dir", str(state_dir)], seams=seams
            )
            self.assertEqual(code, EXIT_OK, err.getvalue())
            self.assertTrue((state_dir / STATUS_HTML_FILENAME).is_file())
            self.assertIn(STATUS_HTML_FILENAME, out.getvalue())

    def test_mode_render_status_corrupt_config_or_state_exits_2(self) -> None:
        for filename in (CONFIG_FILENAME, STATE_FILENAME):
            with self.subTest(corrupt=filename), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp) / "home"
                state_dir = Path(tmp) / "state"
                state_dir.mkdir(mode=PRIVATE_DIR_MODE)
                (state_dir / filename).write_text(
                    "{not valid json", encoding="utf-8", newline="\n"
                )
                seams, _runner, _out, err = make_seams(home, {})
                code = main(
                    ["--mode", "render-status", "--state-dir", str(state_dir)],
                    seams=seams,
                )
                self.assertEqual(code, EXIT_USAGE)
                self.assertIn("ERROR:", err.getvalue())
                self.assertFalse((state_dir / STATUS_HTML_FILENAME).exists())

    def test_install_writes_status_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            state_dir = Path(tmp) / "state"
            claude_bin = Path(tmp) / "claude"
            claude_bin.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
            answers = {
                (ID_COMMAND, "-u"): [(0, "501\n", "")],
                (LAUNCHCTL, "bootout"): [(3, "", "No such process")],
                (LAUNCHCTL, "print"): [
                    (113, "", "Could not find service"),
                    (0, "loaded", ""),
                ],
                (LAUNCHCTL, "enable"): [(0, "", "")],
                (LAUNCHCTL, "bootstrap"): [(0, "", "")],
            }
            seams, _runner, _out, err = make_seams(
                home, answers, claude=str(claude_bin)
            )
            code = main(
                ["--mode", "install", "--state-dir", str(state_dir)], seams=seams
            )
            self.assertEqual(code, EXIT_OK, err.getvalue())
            target = state_dir / STATUS_HTML_FILENAME
            self.assertTrue(target.is_file())
            self.assertIn("Usage Window Primer", target.read_text(encoding="utf-8"))

    def test_tick_writes_status_html_after_ping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            state_dir = Path(tmp) / "state"
            install_config(state_dir)
            ok_stream = stream(
                SYSTEM_INIT, rate_limit_line("allowed", RESET_EPOCH), SUCCESS_RESULT
            )
            answers = {(FAKE_CLAUDE, "-p"): [(0, ok_stream, "")]}
            seams, _runner, _out, err = make_seams(home, answers)
            code = main(["--mode", "tick", "--state-dir", str(state_dir)], seams=seams)
            self.assertEqual(code, EXIT_OK, err.getvalue())
            target = state_dir / STATUS_HTML_FILENAME
            self.assertTrue(target.is_file())
            text = target.read_text(encoding="utf-8")
            self.assertIn("Usage window is open", text)
            self.assertIn("ping succeeded", text)

    def test_mode_render_status_oserror_reports_error_and_exits_failed(self) -> None:
        import cli_modes

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            state_dir = Path(tmp) / "state"
            install_config(state_dir)
            answers = {
                (ID_COMMAND, "-u"): [(0, "501\n", "")],
                (LAUNCHCTL, "print"): [(0, "state = running\n", "")],
            }
            seams, _runner, out, err = make_seams(home, answers)
            with mock.patch.object(
                cli_modes,
                "write_status_html",
                side_effect=OSError(13, "permission denied"),
            ):
                code = main(
                    ["--mode", "render-status", "--state-dir", str(state_dir)],
                    seams=seams,
                )
            self.assertEqual(code, EXIT_FAILED)
            self.assertEqual(out.getvalue(), "")
            self.assertIn("ERROR:", err.getvalue())
            self.assertIn("permission denied", err.getvalue())


if __name__ == "__main__":
    unittest.main()
