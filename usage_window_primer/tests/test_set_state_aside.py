"""``--mode set-state-aside``: an unreadable state file moved away, never deleted."""

from __future__ import annotations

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
from state_store import EMPTY_STATE, STATE_FILENAME, load_state, save_state  # noqa: E402 - same bootstrap
from tick_lock import tick_lock  # noqa: E402 - same bootstrap
from tick_mode import EXIT_SKIPPED  # noqa: E402 - same bootstrap
from usage_window_primer import EXIT_FAILED, EXIT_OK, main  # noqa: E402 - same bootstrap

_ASIDE = f"state.unreadable-{FIXED_NOW:%Y%m%dT%H%M%SZ}"


class SetStateAsideTest(unittest.TestCase):
    """The mode over a temporary state folder."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name) / "home"
        self.state_dir = Path(folder.name) / "state"
        install_config(self.state_dir)
        self.state_file = self.state_dir / STATE_FILENAME

    def run_mode(self) -> tuple[int, str]:
        """The exit code and everything printed."""
        seams, _runner, out, err = make_seams(self.home, {})
        code = main(
            ["--mode", "set-state-aside", "--state-dir", str(self.state_dir)],
            seams=seams,
        )
        return code, out.getvalue() + err.getvalue()

    def damage(self, text: str) -> None:
        """Write *text* where the state belongs."""
        self.state_file.write_text(text, encoding="utf-8", newline="\n")

    def test_an_unreadable_file_is_kept_under_another_name(self) -> None:
        self.damage("{first")
        self.assertEqual(self.run_mode()[0], EXIT_OK)
        self.assertFalse(self.state_file.exists())
        # The next tick starts from an empty state.
        self.assertEqual(load_state(self.state_dir), EMPTY_STATE)
        self.damage("{second")
        code, said = self.run_mode()
        self.assertEqual(code, EXIT_OK)
        self.assertIn(f"{_ASIDE}-2.json", said)
        kept = [self.state_dir / f"{_ASIDE}{end}.json" for end in ("", "-2")]
        self.assertEqual(
            [path.read_text(encoding="utf-8") for path in kept], ["{first", "{second"]
        )

    def test_a_file_that_reads_well_or_is_absent_is_left_alone(self) -> None:
        self.assertEqual(self.run_mode()[0], EXIT_OK)
        save_state(self.state_dir, make_state())
        code, said = self.run_mode()
        self.assertEqual(code, EXIT_OK)
        self.assertIn("nothing was moved", said)
        self.assertTrue(self.state_file.exists())

    def test_a_running_tick_is_not_disturbed(self) -> None:
        self.damage("{")
        with tick_lock(self.state_dir) as free:
            self.assertTrue(free)
            self.assertEqual(self.run_mode()[0], EXIT_SKIPPED)
        self.assertTrue(self.state_file.exists())

    def test_a_move_that_fails_says_so(self) -> None:
        self.damage("{")
        with (
            mock.patch.object(
                state_aside.os, "link", side_effect=OSError(18, "cross-device")
            ),
            mock.patch.object(
                state_aside.os, "rename", side_effect=PermissionError(13, "denied")
            ),
        ):
            code, said = self.run_mode()
        self.assertEqual(code, EXIT_FAILED)
        self.assertIn("denied", said)
        self.assertTrue(self.state_file.exists())

    def test_move_retries_on_link_exists_and_handles_unlink_failure(self) -> None:
        self.damage("{first")
        first_aside = self.state_dir / f"{_ASIDE}.json"
        first_aside.write_text("{occupied", encoding="utf-8", newline="\n")
        # Simulate atomic link succeeding on the -2 candidate after FileExistsError.
        calls = 0

        def fake_link(src: Path, dst: Path, *, follow_symlinks: bool = True) -> None:
            nonlocal calls
            del follow_symlinks
            calls += 1
            if dst.exists():
                raise FileExistsError(17, "exists")
            dst.write_bytes(Path(src).read_bytes())

        with mock.patch.object(state_aside.os, "link", side_effect=fake_link):
            code, said = self.run_mode()
        self.assertEqual(code, EXIT_OK)
        self.assertGreaterEqual(calls, 2)
        self.assertIn(f"{_ASIDE}-2.json", said)
        self.assertEqual(
            (self.state_dir / f"{_ASIDE}-2.json").read_text(encoding="utf-8"), "{first"
        )

        # Unlink failure after link cleans up the backup and reports the error.
        self.damage("{second")
        real_unlink = state_aside.os.unlink

        def fail_source_unlink(path: Path | str) -> None:
            if Path(path) == self.state_file:
                raise PermissionError(13, "locked")
            real_unlink(path)

        with (
            mock.patch.object(state_aside.os, "link", side_effect=fake_link),
            mock.patch.object(state_aside.os, "unlink", side_effect=fail_source_unlink),
        ):
            code, said = self.run_mode()
        self.assertEqual(code, EXIT_FAILED)
        self.assertIn("locked", said)
        self.assertTrue(self.state_file.exists())
        self.assertFalse((self.state_dir / f"{_ASIDE}-3.json").exists())

    def test_move_rename_fallback_retries_on_file_exists_error(self) -> None:
        self.damage("{race")
        real_rename = state_aside.os.rename
        attempts = 0

        def racing_rename(src: Path | str, dst: Path | str) -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise FileExistsError(17, "exists")
            real_rename(src, dst)

        with (
            mock.patch.object(
                state_aside.os, "link", side_effect=OSError(18, "no links")
            ),
            mock.patch.object(state_aside.os, "rename", side_effect=racing_rename),
        ):
            code, said = self.run_mode()
        self.assertEqual(code, EXIT_OK, said)
        self.assertEqual(attempts, 2)
        self.assertIn(f"{_ASIDE}-2.json", said)
        self.assertEqual(
            (self.state_dir / f"{_ASIDE}-2.json").read_text(encoding="utf-8"), "{race"
        )

    @unittest.skipUnless(os.name == "posix", "POSIX permissions check")
    def test_an_unsafe_folder_is_refused(self) -> None:
        self.damage("{")
        self.state_dir.chmod(0o777)
        self.assertEqual(self.run_mode()[0], 2)
        self.assertTrue(self.state_file.exists())


if __name__ == "__main__":
    unittest.main()
