"""Wave 2 regression tests for usage_window_primer (AGT-01 through AGT-06)."""

from __future__ import annotations

import ctypes
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TESTS_DIR = Path(__file__).resolve().parent
_TOOL_ROOT = _TESTS_DIR.parent
sys.path.insert(0, str(_TOOL_ROOT / "src"))
sys.path.insert(0, str(_TESTS_DIR))

from _cli_fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
    FIXED_NOW,
    PRIVATE_DIR_MODE,
    install_config,
    make_seams,
)
import awake_since  # noqa: E402 - same bootstrap
import config_editor  # noqa: E402 - same bootstrap
import launch_agent  # noqa: E402 - same bootstrap
import state_store  # noqa: E402 - same bootstrap
import status_html  # noqa: E402 - same bootstrap
import tick_lock as tick_lock_mod  # noqa: E402 - same bootstrap
import usage_window_primer as uwp  # noqa: E402 - same bootstrap
from window_rules import parse_user_datetime  # noqa: E402 - same bootstrap

_REPARSE_ATTR = 0x400


def _fake_stat(
    mode: int,
    *,
    dev: int = 1,
    ino: int = 100,
    size: int = 0,
    attrs: int = 0,
) -> mock.MagicMock:
    """Build a stat_result-like object with Windows st_file_attributes."""
    result = mock.MagicMock()
    result.st_mode = mode
    result.st_dev = dev
    result.st_ino = ino
    result.st_size = size
    result.st_file_attributes = attrs
    return result


class Agt01TickLockTest(unittest.TestCase):
    """AGT-01: tick_lock refuses symlinks/reparse points, swaps, and tightens mode."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name).resolve() / "state"
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_refuses_reparse_state_dir(self) -> None:
        reparse_dir = _fake_stat(stat.S_IFDIR | 0o700, attrs=_REPARSE_ATTR)
        with (
            mock.patch.object(Path, "lstat", return_value=reparse_dir),
            self.assertRaises(OSError),
            tick_lock_mod.tick_lock(self.state_dir),
        ):
            pass

    def test_refuses_reparse_lock_file(self) -> None:
        real_lstat = Path.lstat
        lock_path = self.state_dir / tick_lock_mod.LOCK_FILENAME

        def fake_lstat(path: Path) -> object:
            if path == lock_path:
                return _fake_stat(stat.S_IFREG | 0o600, attrs=_REPARSE_ATTR)
            return real_lstat(path)

        with (
            mock.patch.object(Path, "lstat", autospec=True, side_effect=fake_lstat),
            self.assertRaises(OSError),
            tick_lock_mod.tick_lock(self.state_dir),
        ):
            pass

    def test_refuses_swapped_lock_file_between_lstat_and_fstat(self) -> None:
        lock_path = self.state_dir / tick_lock_mod.LOCK_FILENAME
        lock_path.write_bytes(b"")
        real_fstat = os.fstat

        def swapped_fstat(fd: int) -> object:
            real = real_fstat(fd)
            return _fake_stat(real.st_mode, dev=real.st_dev, ino=real.st_ino + 999)

        with (
            mock.patch.object(os, "fstat", side_effect=swapped_fstat),
            self.assertRaises(OSError),
            tick_lock_mod.tick_lock(self.state_dir),
        ):
            pass

        # Non-regular fstat after open is also refused.
        def dir_fstat(fd: int) -> object:
            real = real_fstat(fd)
            return _fake_stat(stat.S_IFDIR | 0o700, dev=real.st_dev, ino=real.st_ino)

        with (
            mock.patch.object(os, "fstat", side_effect=dir_fstat),
            self.assertRaises(OSError),
            tick_lock_mod.tick_lock(self.state_dir),
        ):
            pass

    def test_posix_open_uses_nofollow_nonblock_and_fchmod(self) -> None:
        captured_flags: list[int] = []
        fchmod_calls: list[tuple[int, int]] = []
        real_open = os.open

        def fake_open(path: object, flags: int, mode: int = 0o777) -> int:
            captured_flags.append(flags)
            # Strip synthetic POSIX flags before delegating to Windows os.open.
            clean = flags & ~(0x20000 | 0x40000)
            return real_open(str(path), clean, mode)

        with (
            mock.patch.object(os, "O_NOFOLLOW", 0x20000, create=True),
            mock.patch.object(os, "O_NONBLOCK", 0x40000, create=True),
            mock.patch.object(os, "open", side_effect=fake_open),
            mock.patch.object(
                os,
                "fchmod",
                side_effect=lambda fd, m: fchmod_calls.append((fd, m)),
                create=True,
            ),
            mock.patch.object(tick_lock_mod.sys, "platform", "darwin"),
            tick_lock_mod.tick_lock(self.state_dir) as held,
        ):
            self.assertTrue(held)

        self.assertEqual(len(captured_flags), 1)
        self.assertTrue(captured_flags[0] & 0x20000, "O_NOFOLLOW missing")
        self.assertTrue(captured_flags[0] & 0x40000, "O_NONBLOCK missing")
        self.assertEqual(len(fchmod_calls), 1)
        self.assertEqual(fchmod_calls[0][1], 0o600)

    def test_refuses_zero_inode_without_nofollow(self) -> None:
        lock_path = self.state_dir / tick_lock_mod.LOCK_FILENAME
        lock_path.write_bytes(b"")
        real_lstat = Path.lstat
        real_fstat = os.fstat

        def zero_lstat(path: Path) -> object:
            real = real_lstat(path)
            if path == lock_path:
                return _fake_stat(
                    real.st_mode, dev=real.st_dev, ino=0, size=real.st_size
                )
            return real

        def zero_fstat(fd: int) -> object:
            real = real_fstat(fd)
            return _fake_stat(real.st_mode, dev=real.st_dev, ino=0, size=real.st_size)

        with (
            mock.patch.object(os, "O_NOFOLLOW", 0, create=True),
            mock.patch.object(Path, "lstat", autospec=True, side_effect=zero_lstat),
            mock.patch.object(os, "fstat", side_effect=zero_fstat),
            self.assertRaisesRegex(OSError, "swap"),
            tick_lock_mod.tick_lock(self.state_dir),
        ):
            pass

    def test_creation_race_uses_o_excl_and_fails_closed(self) -> None:
        captured_flags: list[int] = []
        real_open = os.open

        def fake_open(path: object, flags: int, mode: int = 0o777) -> int:
            captured_flags.append(flags)
            return real_open(str(path), flags, mode)

        with (
            mock.patch.object(os, "open", side_effect=fake_open),
            tick_lock_mod.tick_lock(self.state_dir) as held,
        ):
            self.assertTrue(held)

        self.assertEqual(len(captured_flags), 1)
        self.assertTrue(captured_flags[0] & os.O_CREAT, "O_CREAT missing")
        self.assertTrue(captured_flags[0] & os.O_EXCL, "O_EXCL missing")


class Agt02ConfigEditorRecursionTest(unittest.TestCase):
    """AGT-02: --config-json catches RecursionError on deeply nested JSON."""

    def test_deeply_nested_config_json_returns_usage_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            state_dir = home / "state"
            install_config(state_dir, enabled=("claude",))
            seams, _runner, _out, err = make_seams(home, {})
            with mock.patch.object(
                config_editor.json, "loads", side_effect=RecursionError("too deep")
            ):
                code = uwp.main(
                    [
                        "--mode",
                        "set-config",
                        "--state-dir",
                        str(state_dir),
                        "--config-json",
                        "{}",
                    ],
                    seams=seams,
                )
            self.assertEqual(code, uwp.EXIT_USAGE)
            self.assertIn("not valid JSON", err.getvalue())


class Agt03TrayBundleIdTest(unittest.TestCase):
    """AGT-03: read_tray_bundle_ids uses nofollow, catches RecursionError, validates id."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.layout = Path(self._tmp.name).resolve() / "layout.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_refuses_reparse_layout(self) -> None:
        self.layout.write_bytes(b'{"bundle_id": "local.example.app"}')
        reparse = _fake_stat(stat.S_IFREG | 0o600, attrs=_REPARSE_ATTR)
        with (
            mock.patch.object(Path, "lstat", return_value=reparse),
            self.assertRaises(launch_agent.AgentError),
        ):
            launch_agent.read_tray_bundle_ids(self.layout)

        # Plain OSError (e.g. PermissionError) also wraps as AgentError.
        with (
            mock.patch.object(
                launch_agent,
                "read_bytes_nofollow",
                side_effect=PermissionError("denied"),
            ),
            self.assertRaises(launch_agent.AgentError),
        ):
            launch_agent.read_tray_bundle_ids(self.layout)

    def test_catches_recursion_error(self) -> None:
        self.layout.write_bytes(b'{"bundle_id": "local.example.app"}')
        with (
            mock.patch.object(
                launch_agent.json, "loads", side_effect=RecursionError("too deep")
            ),
            self.assertRaises(launch_agent.AgentError),
        ):
            launch_agent.read_tray_bundle_ids(self.layout)

    def test_rejects_control_chars_and_invalid_bundle_id(self) -> None:
        for bad in (
            "local.example\napp",
            "local.example.app\n",
            "local.example\x85app",
            "-bad.id",
            "has space",
        ):
            with self.subTest(bundle_id=bad):
                self.layout.write_bytes(json.dumps({"bundle_id": bad}).encode("utf-8"))
                with self.assertRaisesRegex(launch_agent.AgentError, "no valid string"):
                    launch_agent.read_tray_bundle_ids(self.layout)


class Agt04ParseUserDatetimeMarginTest(unittest.TestCase):
    """AGT-04: parse_user_datetime enforces the same 2-day margin as from_utc_iso."""

    def test_rejects_timestamps_within_two_days_of_limits(self) -> None:
        for edge in (
            "0001-01-01T00:00:00Z",
            "0001-01-02T23:59:59Z",
            "9999-12-31T23:59:59Z",
        ):
            with self.subTest(edge=edge), self.assertRaises(ValueError):
                parse_user_datetime(edge)


class Agt05BoundedNofollowReadsTest(unittest.TestCase):
    """AGT-05: config.json, state.json, and log reads refuse links and enforce byte caps."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name).resolve() / "state"
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_load_config_refuses_reparse_point(self) -> None:
        install_config(self.state_dir, enabled=("claude",))
        reparse = _fake_stat(stat.S_IFREG | 0o600, attrs=_REPARSE_ATTR)
        with (
            mock.patch.object(Path, "lstat", return_value=reparse),
            self.assertRaises(state_store.StoreError) as caught,
        ):
            state_store.load_config(self.state_dir)
        self.assertIn("reparse", str(caught.exception))

    def test_append_log_refuses_reparse_point(self) -> None:
        log = self.state_dir / state_store.LOG_FILENAME
        log.write_bytes(b"old\n")
        reparse = _fake_stat(stat.S_IFREG | 0o600, attrs=_REPARSE_ATTR)
        with (
            mock.patch.object(Path, "lstat", return_value=reparse),
            self.assertRaises(OSError),
        ):
            state_store.append_log(self.state_dir, "new")

    def test_write_status_html_refuses_reparse_log(self) -> None:
        log = self.state_dir / state_store.LOG_FILENAME
        log.write_bytes(b"old\n")
        reparse = _fake_stat(stat.S_IFREG | 0o600, attrs=_REPARSE_ATTR)
        with (
            mock.patch.object(Path, "lstat", return_value=reparse),
            self.assertRaises(OSError),
        ):
            status_html.write_status_html(
                self.state_dir, None, state_store.EMPTY_STATE, now=FIXED_NOW
            )

    def test_load_state_refuses_reparse_point(self) -> None:
        state_store.save_state(self.state_dir, state_store.EMPTY_STATE)
        reparse = _fake_stat(stat.S_IFREG | 0o600, attrs=_REPARSE_ATTR)
        with (
            mock.patch.object(Path, "lstat", return_value=reparse),
            self.assertRaises(state_store.StoreError) as caught,
        ):
            state_store.load_state(self.state_dir)
        self.assertIn("reparse", str(caught.exception))

    def test_refuses_oversized_config_state_and_log(self) -> None:
        with self.subTest(target="config.json"):
            (self.state_dir / state_store.CONFIG_FILENAME).write_bytes(b"x" * 2048)
            with (
                mock.patch.object(state_store, "JSON_FILE_MAX_BYTES", 1024),
                self.assertRaises(state_store.StoreError),
            ):
                state_store.load_config(self.state_dir)

        with self.subTest(target="state.json"):
            (self.state_dir / state_store.STATE_FILENAME).write_bytes(b"x" * 2048)
            with (
                mock.patch.object(state_store, "JSON_FILE_MAX_BYTES", 1024),
                self.assertRaises(state_store.StoreError),
            ):
                state_store.load_state(self.state_dir)

        with self.subTest(target="usage_window_primer.log"):
            (self.state_dir / state_store.LOG_FILENAME).write_bytes(b"x" * 2048)
            with (
                mock.patch.object(state_store, "LOG_FILE_MAX_BYTES", 1024),
                self.assertRaises(OSError),
            ):
                state_store.append_log(self.state_dir, "new")


class Agt06AwakeSinceCtypesTest(unittest.TestCase):
    """AGT-06: libc.sysctlbyname configures explicit argtypes and restype."""

    def test_sysctlbyname_configures_argtypes_and_restype(self) -> None:
        fake_fn = mock.MagicMock(return_value=0)
        fake_libc = mock.MagicMock()
        fake_libc.sysctlbyname = fake_fn
        with mock.patch.object(ctypes, "CDLL", return_value=fake_libc):
            awake_since._kernel_seconds("kern.boottime")
        self.assertEqual(fake_fn.restype, ctypes.c_int)
        self.assertEqual(
            list(fake_fn.argtypes),
            [
                ctypes.c_char_p,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_size_t),
                ctypes.c_void_p,
                ctypes.c_size_t,
            ],
        )


if __name__ == "__main__":
    unittest.main()
