"""``--mode reset-config``: an unreadable config moved aside, and defaults that ping nothing."""

from __future__ import annotations

import contextlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT))
sys.path.insert(0, str(_TOOL_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import FIXED_NOW, install_config, make_seams, make_state  # noqa: E402 - import follows the sys.path bootstrap above
import state_aside  # noqa: E402 - same bootstrap
from state_store import (  # noqa: E402 - same bootstrap
    CONFIG_FILENAME,
    STATE_FILENAME,
    TARGET_IDS,
    load_config,
    save_state,
)
from tick_lock import tick_lock  # noqa: E402 - same bootstrap
from tick_mode import EXIT_SKIPPED  # noqa: E402 - same bootstrap
from usage_window_primer import EXIT_FAILED, EXIT_OK, main  # noqa: E402 - same bootstrap

_ASIDE = f"config.unreadable-{FIXED_NOW:%Y%m%dT%H%M%SZ}.json"


class ResetConfigTest(unittest.TestCase):
    """The mode over a temporary state folder."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name) / "home"
        self.state_dir = Path(folder.name) / "state"
        install_config(self.state_dir)
        self.config_file = self.state_dir / CONFIG_FILENAME

    def run_mode(self, mode: str = "reset-config") -> tuple[int, str, int]:
        """The exit code, everything printed, and how many commands ran."""
        seams, runner, out, err = make_seams(self.home, {})
        code = main(["--mode", mode, "--state-dir", str(self.state_dir)], seams=seams)
        return code, out.getvalue() + err.getvalue(), len(runner.calls)

    def damage(self, text: str = "{bad") -> None:
        """Write *text* where the config belongs."""
        self.config_file.write_text(text, encoding="utf-8", newline="\n")

    def test_the_bad_file_is_kept_and_the_defaults_ping_nothing(self) -> None:
        save_state(self.state_dir, make_state())
        self.damage()
        code, said, _ran = self.run_mode()
        self.assertEqual(code, EXIT_OK, said)
        self.assertIn(_ASIDE, said)
        kept = (self.state_dir / _ASIDE).read_text(encoding="utf-8")
        self.assertEqual(kept, "{bad")
        config = load_config(self.state_dir)
        assert config is not None
        self.assertEqual(set(config.targets), set(TARGET_IDS))
        for target in config.targets.values():
            self.assertFalse(target.enabled)
            self.assertFalse(target.show_usage)
        self.assertEqual((config.poll_minutes, config.start), (5, None))
        self.assertTrue((self.state_dir / "status.html").is_file())
        # The tick after a reset contacts no service at all.
        code, said, ran = self.run_mode("tick")
        self.assertEqual((code, ran), (EXIT_OK, 0), said)

    def test_a_config_that_reads_well_is_left_alone(self) -> None:
        before = self.config_file.read_bytes()
        code, said, _ran = self.run_mode()
        self.assertEqual(code, EXIT_OK)
        self.assertIn("nothing was changed", said)
        self.assertEqual(self.config_file.read_bytes(), before)

    def assert_defaults(self) -> None:
        """The config is there, and pings nothing."""
        config = load_config(self.state_dir)
        assert config is not None
        self.assertFalse(
            any(t.enabled or t.show_usage for t in config.targets.values())
        )

    def test_an_absent_config_gets_the_defaults_with_nothing_to_keep(self) -> None:
        self.config_file.unlink()
        code, said, _ran = self.run_mode()
        self.assertEqual(code, EXIT_OK, said)
        self.assertIn("Found no config.json", said)
        self.assert_defaults()
        self.assertEqual(list(self.state_dir.glob("config.unreadable-*")), [])

    def test_an_absent_config_that_cannot_be_written_says_so(self) -> None:
        self.config_file.unlink()
        with mock.patch.object(
            state_aside, "save_config", side_effect=OSError(28, "disk full")
        ):
            code, said, _ran = self.run_mode()
        self.assertEqual(code, EXIT_FAILED)
        self.assertIn("disk full", said)
        self.assertFalse(self.config_file.exists())

    def test_a_folder_that_is_not_there_is_made(self) -> None:
        # Or the tray's button would leave its row standing.
        self.state_dir = self.state_dir / "absent"
        self.assertEqual(self.run_mode()[0], EXIT_OK)
        self.assert_defaults()

    def test_the_bad_file_stays_until_the_defaults_take_its_place(self) -> None:
        # A kill at the write leaves the tray a file to offer the button for.
        self.damage()

        def killed(*_args: object) -> None:
            self.assertEqual(self.config_file.read_text(encoding="utf-8"), "{bad")
            raise KeyboardInterrupt

        def copy_link(src: Path, dst: Path, *, follow_symlinks: bool = True) -> None:
            del follow_symlinks
            if Path(dst).exists():
                raise FileExistsError(17, "exists")
            Path(dst).write_bytes(Path(src).read_bytes())

        link_cm = (
            mock.patch.object(state_aside.os, "link", side_effect=copy_link)
            if os.name != "posix"
            else contextlib.nullcontext()
        )
        with (
            link_cm,
            mock.patch.object(state_aside, "save_config", side_effect=killed),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.run_mode()
        self.assertEqual(self.config_file.read_text(encoding="utf-8"), "{bad")
        with link_cm:
            code, said, _ran = self.run_mode()
        self.assertEqual(code, EXIT_OK, said)
        self.assert_defaults()

    def test_a_file_that_cannot_be_linked_is_renamed(self) -> None:
        # A folder in its place, or a disk with no hard links.
        for error in (PermissionError(1, "no links"), NotImplementedError()):
            with self.subTest(error=error):
                self.damage()
                with mock.patch.object(state_aside.os, "link", side_effect=error):
                    code, said, _ran = self.run_mode()
                self.assertEqual(code, EXIT_OK, said)
                self.assert_defaults()
        self.assertEqual(len(list(self.state_dir.glob("config.unreadable-*"))), 2)

    def test_a_renamed_file_goes_back_when_the_write_fails(self) -> None:
        self.damage()
        full = OSError(28, "disk full")
        rename = state_aside.os.rename
        for back in (True, False):
            with self.subTest(back=back):
                moves = [rename, rename if back else mock.Mock(side_effect=full)]
                with (
                    mock.patch.object(state_aside.os, "link", side_effect=full),
                    mock.patch.object(state_aside, "save_config", side_effect=full),
                    mock.patch.object(
                        state_aside.os,
                        "rename",
                        side_effect=lambda *a: moves.pop(0)(*a),
                    ),
                ):
                    code, said, _ran = self.run_mode()
                self.assertEqual(code, EXIT_FAILED)
                self.assertIn("ERROR: cannot write config.json", said)
                self.assertEqual(self.config_file.exists(), back)
                self.assertEqual(f"it is kept as {_ASIDE}" in said, not back)
        # The tray offers the button for a missing file too.
        self.assertEqual(self.run_mode()[0], EXIT_OK)
        self.assert_defaults()

    def test_a_running_tick_is_not_disturbed(self) -> None:
        self.damage()
        with tick_lock(self.state_dir) as free:
            self.assertTrue(free)
            self.assertEqual(self.run_mode()[0], EXIT_SKIPPED)
        self.assertEqual(self.config_file.read_text(encoding="utf-8"), "{bad")

    def test_a_move_that_fails_changes_nothing(self) -> None:
        self.damage()
        denied = PermissionError(13, "denied")
        with (
            mock.patch.object(state_aside.os, "link", side_effect=denied),
            mock.patch.object(state_aside.os, "rename", side_effect=denied),
        ):
            code, said, _ran = self.run_mode()
        self.assertEqual(code, EXIT_FAILED)
        self.assertIn("denied", said)
        self.assertEqual(self.config_file.read_text(encoding="utf-8"), "{bad")

    def test_a_write_that_fails_leaves_the_file_and_no_copy(self) -> None:
        self.damage()
        with mock.patch.object(
            state_aside, "save_config", side_effect=OSError(28, "disk full")
        ):
            code, said, _ran = self.run_mode()
        self.assertEqual(code, EXIT_FAILED)
        self.assertIn("disk full", said)
        self.assertEqual(self.config_file.read_text(encoding="utf-8"), "{bad")
        self.assertFalse((self.state_dir / _ASIDE).exists())

    def test_a_state_that_cannot_be_read_either_does_not_stop_it(self) -> None:
        self.damage()
        (self.state_dir / STATE_FILENAME).write_bytes(b"{")
        self.assertEqual(self.run_mode()[0], EXIT_OK)
        self.assertIsNotNone(load_config(self.state_dir))
        self.assertFalse((self.state_dir / "status.html").exists())

    @unittest.skipUnless(os.name == "posix", "POSIX permissions check")
    def test_an_unsafe_folder_is_refused(self) -> None:
        self.damage()
        self.state_dir.chmod(0o777)
        self.assertEqual(self.run_mode()[0], 2)
        self.assertEqual(self.config_file.read_text(encoding="utf-8"), "{bad")


if __name__ == "__main__":
    unittest.main()
