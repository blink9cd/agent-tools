"""Regression tests for headless streams, launchctl enable, and agy confirm."""

from __future__ import annotations

import dataclasses
import os
import stat
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

_TESTS_DIR = Path(__file__).resolve().parent
_TOOL_ROOT = _TESTS_DIR.parent
sys.path.insert(0, str(_TOOL_ROOT / "src"))
sys.path.insert(0, str(_TESTS_DIR))

from _cli_fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
    FAKE_AGY,
    FIXED_NOW,
    install_config,
    make_seams,
)
from _fakes import RunResult, ScriptedRunner, agy_usage_json  # noqa: E402 - same bootstrap
import headless_streams  # noqa: E402 - same bootstrap
import launch_agent  # noqa: E402 - same bootstrap
import state_store  # noqa: E402 - same bootstrap
import usage_window_primer as uwp  # noqa: E402 - same bootstrap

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


class Agt07HeadlessStreamsGuardTest(unittest.TestCase):
    """Headless streams validate state_dir first, guard links, and rotate logs."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve()
        self.state_dir = self.home / "state"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_main_refuses_unsafe_state_dir_before_opening_headless_logs(self) -> None:
        self.state_dir.mkdir()
        seams, _runner, _out, _err = make_seams(self.home, {})
        seams = dataclasses.replace(seams, out=None, err=None)
        with mock.patch.object(
            uwp, "state_dir_problem", return_value="the state directory is a symlink"
        ):
            code = uwp.main(
                ["--mode", "tick", "--state-dir", str(self.state_dir)], seams=seams
            )
        self.assertEqual(code, uwp.EXIT_USAGE)
        self.assertFalse((self.state_dir / headless_streams.OUT_LOG_NAME).exists())
        self.assertFalse((self.state_dir / headless_streams.ERR_LOG_NAME).exists())

        # When only stdout is missing, stderr receives the ERROR line without touching disk.
        seams2, _runner2, _out2, err2 = make_seams(self.home, {})
        seams2 = dataclasses.replace(seams2, out=None)
        with mock.patch.object(
            uwp, "state_dir_problem", return_value="the state directory is a symlink"
        ):
            code2 = uwp.main(
                ["--mode", "tick", "--state-dir", str(self.state_dir)], seams=seams2
            )
        self.assertEqual(code2, uwp.EXIT_USAGE)
        self.assertIn("ERROR:", err2.getvalue())

    def test_open_missing_streams_refuses_reparse_log(self) -> None:
        self.state_dir.mkdir()
        err_log = self.state_dir / headless_streams.ERR_LOG_NAME
        err_log.write_bytes(b"hi\n")
        real_lstat = Path.lstat

        def fake_lstat(path: Path) -> object:
            if path == err_log:
                return _fake_stat(stat.S_IFREG | 0o600, attrs=_REPARSE_ATTR)
            return real_lstat(path)

        with (
            mock.patch.object(Path, "lstat", autospec=True, side_effect=fake_lstat),
            self.assertRaises(OSError),
        ):
            headless_streams.open_missing_streams(None, None, self.state_dir)

        # Given stdout stays open when opening stderr fails.
        given_out = mock.MagicMock()
        with (
            mock.patch.object(Path, "lstat", autospec=True, side_effect=fake_lstat),
            self.assertRaises(OSError),
        ):
            headless_streams.open_missing_streams(given_out, None, self.state_dir)
        given_out.close.assert_not_called()

        # Unsafe state_dir (reparse point or regular file) is refused.
        reparse_dir = _fake_stat(stat.S_IFDIR | 0o700, attrs=_REPARSE_ATTR)
        with (
            mock.patch.object(Path, "lstat", return_value=reparse_dir),
            self.assertRaises(OSError),
        ):
            headless_streams.open_missing_streams(None, None, self.state_dir)

        file_state = self.home / "not_a_dir"
        file_state.write_bytes(b"x")
        with self.assertRaises(OSError):
            headless_streams.open_missing_streams(None, None, file_state)

        # Non-regular log path (directory) is refused.
        err_log.unlink()
        err_log.mkdir()
        with self.assertRaises(OSError):
            headless_streams.open_missing_streams(given_out, None, self.state_dir)
        err_log.rmdir()

        # Non-regular fstat and inode swap after open are refused.
        err_log.write_bytes(b"ok\n")
        real_fstat = os.fstat

        def dir_fstat(fd: int) -> object:
            real = real_fstat(fd)
            return _fake_stat(stat.S_IFDIR | 0o700, dev=real.st_dev, ino=real.st_ino)

        with (
            mock.patch.object(os, "fstat", side_effect=dir_fstat),
            self.assertRaises(OSError),
        ):
            headless_streams.open_missing_streams(given_out, None, self.state_dir)

        def swapped_fstat(fd: int) -> object:
            real = real_fstat(fd)
            return _fake_stat(real.st_mode, dev=real.st_dev, ino=real.st_ino + 999)

        with (
            mock.patch.object(os, "fstat", side_effect=swapped_fstat),
            self.assertRaises(OSError),
        ):
            headless_streams.open_missing_streams(given_out, None, self.state_dir)

    def test_open_missing_streams_rotates_oversized_log(self) -> None:
        self.state_dir.mkdir()
        err_log = self.state_dir / headless_streams.ERR_LOG_NAME
        err_log.write_bytes(b"x" * 2048)
        with (
            mock.patch.object(headless_streams, "LOG_MAX_BYTES", 1024),
            headless_streams.missing_streams_opened(None, None, self.state_dir) as (
                _out,
                err,
            ),
        ):
            print("fresh", file=err)
        self.assertEqual(err_log.read_text(encoding="utf-8"), "fresh\n")
        backup = self.state_dir / f"{headless_streams.ERR_LOG_NAME}.1"
        self.assertTrue(backup.is_file())
        self.assertEqual(backup.stat().st_size, 2048)

    def test_posix_open_uses_nonblock_and_fchmod(self) -> None:
        self.state_dir.mkdir()
        captured_flags: list[int] = []
        fchmod_calls: list[tuple[int, int]] = []
        real_open = os.open

        def fake_open(path: object, flags: int, mode: int = 0o777) -> int:
            captured_flags.append(flags)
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
            mock.patch.object(headless_streams.sys, "platform", "darwin"),
            headless_streams.missing_streams_opened(
                None, mock.MagicMock(), self.state_dir
            ),
        ):
            pass

        self.assertEqual(len(captured_flags), 1)
        self.assertTrue(captured_flags[0] & 0x20000, "O_NOFOLLOW missing")
        self.assertTrue(captured_flags[0] & 0x40000, "O_NONBLOCK missing")
        self.assertEqual(len(fchmod_calls), 1)
        self.assertEqual(fchmod_calls[0][1], 0o600)

    def test_refuses_zero_inode_without_nofollow(self) -> None:
        self.state_dir.mkdir()
        err_log = self.state_dir / headless_streams.ERR_LOG_NAME
        err_log.write_bytes(b"ok\n")
        real_lstat = Path.lstat
        real_fstat = os.fstat

        def zero_lstat(path: Path) -> object:
            real = real_lstat(path)
            if path == err_log:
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
        ):
            headless_streams.open_missing_streams(
                mock.MagicMock(), None, self.state_dir
            )

    def test_creation_race_uses_o_excl_and_fails_closed(self) -> None:
        self.state_dir.mkdir()
        captured_flags: list[int] = []
        real_open = os.open

        def fake_open(path: object, flags: int, mode: int = 0o777) -> int:
            captured_flags.append(flags)
            return real_open(str(path), flags, mode)

        with (
            mock.patch.object(os, "open", side_effect=fake_open),
            headless_streams.missing_streams_opened(
                None, mock.MagicMock(), self.state_dir
            ),
        ):
            pass

        self.assertEqual(len(captured_flags), 1)
        self.assertTrue(captured_flags[0] & os.O_CREAT, "O_CREAT missing")
        self.assertTrue(captured_flags[0] & os.O_EXCL, "O_EXCL missing")

    def test_ensure_safe_dir_rechecks_lstat_after_mkdir(self) -> None:
        calls = 0

        def racing_lstat(path: Path) -> object:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise FileNotFoundError(str(path))
            return _fake_stat(stat.S_IFDIR | 0o700, attrs=_REPARSE_ATTR)

        with (
            mock.patch.object(Path, "lstat", autospec=True, side_effect=racing_lstat),
            self.assertRaisesRegex(OSError, "reparse"),
        ):
            headless_streams._ensure_safe_dir(self.state_dir)

    def test_main_catches_oserror_from_missing_streams_opened(self) -> None:
        self.state_dir.mkdir()
        seams, _runner, _out, err = make_seams(self.home, {})
        seams = dataclasses.replace(seams, out=None)
        with mock.patch.object(
            uwp,
            "missing_streams_opened",
            side_effect=OSError("task.out.log was replaced"),
        ):
            code = uwp.main(
                ["--mode", "tick", "--state-dir", str(self.state_dir)], seams=seams
            )
        self.assertEqual(code, uwp.EXIT_USAGE)
        self.assertIn("ERROR: task.out.log was replaced", err.getvalue())

        # When stderr is also None, main returns EXIT_USAGE without crashing.
        seams_headless, _r2, _o2, _e2 = make_seams(self.home, {})
        seams_headless = dataclasses.replace(seams_headless, out=None, err=None)
        with mock.patch.object(
            uwp,
            "missing_streams_opened",
            side_effect=OSError("task.out.log was replaced"),
        ):
            code2 = uwp.main(
                ["--mode", "tick", "--state-dir", str(self.state_dir)],
                seams=seams_headless,
            )
        self.assertEqual(code2, uwp.EXIT_USAGE)


class Agt08LaunchAgentEnableTest(unittest.TestCase):
    """install_agent runs launchctl enable before bootstrap."""

    def test_install_agent_enables_before_bootstrap(self) -> None:
        ok: RunResult = (0, "", "")
        not_found: RunResult = (113, "", "Could not find service")
        target = f"gui/501/{launch_agent.LAUNCHD_LABEL}"
        runner = ScriptedRunner(
            {
                (launch_agent.ID_COMMAND, "-u"): [(0, "501\n", "")],
                (launch_agent.LAUNCHCTL, "bootout"): [ok],
                (launch_agent.LAUNCHCTL, "enable"): [ok],
                (launch_agent.LAUNCHCTL, "bootstrap"): [ok],
                (launch_agent.LAUNCHCTL, "print"): [not_found, ok],
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            plist = Path(tmp) / "a.plist"
            launch_agent.install_agent(
                plist, b"<plist/>", runner, sleep=lambda _s: None
            )
        cmds = runner.commands()
        self.assertIn([launch_agent.LAUNCHCTL, "enable", target], cmds)
        enable_idx = cmds.index([launch_agent.LAUNCHCTL, "enable", target])
        boot_idx = next(i for i, c in enumerate(cmds) if c[1] == "bootstrap")
        self.assertLess(enable_idx, boot_idx)

        # A failing launchctl enable aborts before bootstrap with AgentError.
        fail_runner = ScriptedRunner(
            {
                (launch_agent.ID_COMMAND, "-u"): [(0, "501\n", "")],
                (launch_agent.LAUNCHCTL, "bootout"): [ok],
                (launch_agent.LAUNCHCTL, "enable"): [(1, "", "enable denied")],
                (launch_agent.LAUNCHCTL, "print"): [not_found],
            }
        )
        with (
            tempfile.TemporaryDirectory() as tmp,
            self.assertRaisesRegex(launch_agent.AgentError, "enable denied"),
        ):
            launch_agent.install_agent(
                Path(tmp) / "a.plist",
                b"<plist/>",
                fail_runner,
                sleep=lambda _s: None,
            )


class Agt09ConfirmedSnapshotUsageTest(unittest.TestCase):
    """run_targets_tick records post-ping confirm snapshot into usage."""

    def test_agy_ping_records_post_ping_confirm_snapshot_into_usage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            state_dir = home / "state"
            install_config(state_dir, enabled=("agy_3p",), show_usage=("agy_3p",))
            pre_usage = agy_usage_json(
                third_party_5h_rem=1.0,
                third_party_5h_reset="1970-01-01T00:00:00Z",
                third_party_weekly_rem=0.88,
            )
            post_reset = (FIXED_NOW + timedelta(hours=5)).isoformat()
            post_usage = agy_usage_json(
                third_party_5h_rem=0.95,
                third_party_5h_reset=post_reset,
                third_party_weekly_rem=0.84,
            )
            answers: dict[tuple[str, str], list[RunResult]] = {
                (FAKE_AGY, "usage"): [(0, pre_usage, ""), (0, post_usage, "")],
                (FAKE_AGY, "--print"): [(0, '{"result":"ok"}\n', "")],
            }
            seams, _runner, _out, err = make_seams(home, answers)
            code = uwp.main(
                ["--mode", "tick", "--state-dir", str(state_dir)], seams=seams
            )
            self.assertEqual(code, uwp.EXIT_OK, err.getvalue())
            loaded = state_store.load_state(state_dir)
            usage = loaded.targets["agy_3p"].usage
            self.assertIsNotNone(usage)
            assert usage is not None
            five_hour = next(lim for lim in usage.limits if lim.kind == "five_hour")
            self.assertAlmostEqual(five_hour.remaining, 0.95)
            self.assertEqual(five_hour.resets_at, FIXED_NOW + timedelta(hours=5))

    def test_confirm_merges_buckets_without_dropping_other_targets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            state_dir = home / "state"
            install_config(
                state_dir,
                enabled=("agy_3p",),
                show_usage=("agy_3p", "agy_gemini"),
            )
            pre_usage = agy_usage_json(
                gemini_5h_rem=0.80,
                gemini_5h_reset=(FIXED_NOW + timedelta(hours=4)).isoformat(),
                third_party_5h_rem=1.0,
                third_party_5h_reset="1970-01-01T00:00:00Z",
                third_party_weekly_rem=0.88,
            )
            post_reset = (FIXED_NOW + timedelta(hours=5)).isoformat()
            # Post-ping confirm omits gemini's group; gemini's prior bucket must survive.
            post_usage_partial = (
                '{"command": {"data": {"groups": [{"name": "Claude and GPT models", '
                '"buckets": [{"id": "3p-5h", "remaining_fraction": 0.92, '
                f'"reset_time": "{post_reset}"'
                "}]}]}}}"
            )
            answers: dict[tuple[str, str], list[RunResult]] = {
                (FAKE_AGY, "usage"): [(0, pre_usage, ""), (0, post_usage_partial, "")],
                (FAKE_AGY, "--print"): [(0, '{"result":"ok"}\n', "")],
            }
            seams, _runner, _out, err = make_seams(home, answers)
            code = uwp.main(
                ["--mode", "tick", "--state-dir", str(state_dir)], seams=seams
            )
            self.assertEqual(code, uwp.EXIT_OK, err.getvalue())
            loaded = state_store.load_state(state_dir)
            gemini_usage = loaded.targets["agy_gemini"].usage
            self.assertIsNotNone(gemini_usage)
            assert gemini_usage is not None
            self.assertEqual(gemini_usage.status, "ok")
            gemini_5h = next(
                lim for lim in gemini_usage.limits if lim.kind == "five_hour"
            )
            self.assertAlmostEqual(gemini_5h.remaining, 0.80)

    def test_unchanged_tick_reports_tray_json_oserror_instead_of_crashing(self) -> None:
        import tray_view

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            state_dir = home / "state"
            install_config(state_dir, enabled=("claude",))
            state_store.save_state(
                state_dir,
                state_store.PrimerState(
                    targets={
                        **state_store.EMPTY_STATE.targets,
                        "claude": state_store.TargetState(
                            FIXED_NOW + timedelta(hours=4),
                            "server",
                            FIXED_NOW,
                            FIXED_NOW,
                            "ok",
                            0,
                            None,
                        ),
                    }
                ),
            )
            seams, _runner, _out, err = make_seams(home, {})
            with mock.patch.object(
                tray_view,
                "write_tray_json",
                side_effect=OSError(28, "disk full"),
            ):
                code = uwp.main(
                    ["--mode", "tick", "--state-dir", str(state_dir)], seams=seams
                )
            self.assertEqual(code, uwp.EXIT_FAILED)
            self.assertIn("could not write tray status", err.getvalue())
            self.assertIn("disk full", err.getvalue())


if __name__ == "__main__":
    unittest.main()
