#!/usr/bin/env python3
"""Tests for macOS app-handoff notifications (`app_handoff.py`).

Every test passes a fake runner and a temporary state directory so no real
notification is shown and no subprocess runs.
"""

from __future__ import annotations

import json
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import app_handoff  # noqa: E402 - import follows the sys.path bootstrap above
import desktop_notify  # noqa: E402 - import follows the sys.path bootstrap above
from desktop_notify import NotifyResult  # noqa: E402 - import follows the sys.path bootstrap above
from test_desktop_notify import FakeRun  # noqa: E402 - import follows the sys.path bootstrap above


def _write_allowed(state: Path, payload: object = None) -> None:
    """Write `app-notifications.json` inside `state`."""
    data = {"allowed": True} if payload is None else payload
    (state / app_handoff.NOTIFICATIONS_FILE).write_bytes(
        json.dumps(data).encode("utf-8")
    )


class ReExportTests(unittest.TestCase):
    """`desktop_notify` re-exports the app-handoff API and defines `SKIPPED`."""

    def test_notify_result_has_skipped(self) -> None:
        self.assertEqual(NotifyResult.SKIPPED.value, "skipped")

    def test_desktop_notify_reexports_app_handoff_functions(self) -> None:
        self.assertIs(desktop_notify.alert_url, app_handoff.alert_url)
        self.assertIs(
            desktop_notify.app_notifications_allowed,
            app_handoff.app_notifications_allowed,
        )
        self.assertIs(desktop_notify.handoff, app_handoff.handoff)
        self.assertIs(desktop_notify.notify_app, app_handoff.notify_app)


class AlertUrlTests(unittest.TestCase):
    """`alert_url` validates custom URL schemes and builds `<scheme>://alert`."""

    def test_valid_schemes_return_alert_url(self) -> None:
        self.assertEqual(app_handoff.alert_url("a"), "a://alert")
        self.assertEqual(
            app_handoff.alert_url("sourcewarden-tray2"),
            "sourcewarden-tray2://alert",
        )
        max_scheme = "A" + "b" * (app_handoff.MAX_SCHEME_CHARS - 1)
        self.assertEqual(app_handoff.alert_url(max_scheme), f"{max_scheme}://alert")

    def test_invalid_schemes_raise_value_error(self) -> None:
        invalid_schemes = (
            "",
            "1abc",
            "-abc",
            "bad_scheme",
            "bad:scheme",
            "bad/scheme",
            "bad scheme",
            "abc\n",
            "a" * (app_handoff.MAX_SCHEME_CHARS + 1),
        )
        for bad in invalid_schemes:
            with self.subTest(scheme=bad):
                with self.assertRaises(ValueError):
                    app_handoff.alert_url(bad)


class AppNotificationsAllowedTests(unittest.TestCase):
    """`app_notifications_allowed` reads `app-notifications.json` safely."""

    def test_true_when_allowed_is_boolean_true(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            _write_allowed(state, {"allowed": True, "updated": "2026-12-27"})
            self.assertTrue(app_handoff.app_notifications_allowed(state))

    def test_false_when_file_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(app_handoff.app_notifications_allowed(Path(tmp)))

    def test_false_for_non_true_or_non_boolean_allowed_values(self) -> None:
        cases: tuple[object, ...] = (
            {"allowed": False},
            {},
            {"allowed": 1},
            {"allowed": "true"},
            ["allowed"],
            True,
        )
        for payload in cases:
            with self.subTest(payload=payload):
                with tempfile.TemporaryDirectory() as tmp:
                    state = Path(tmp)
                    _write_allowed(state, payload)
                    self.assertFalse(app_handoff.app_notifications_allowed(state))

    def test_false_for_invalid_json_and_invalid_utf8(self) -> None:
        for raw in (b"{not json", b"\xff\xfe"):
            with self.subTest(raw=raw):
                with tempfile.TemporaryDirectory() as tmp:
                    state = Path(tmp)
                    (state / app_handoff.NOTIFICATIONS_FILE).write_bytes(raw)
                    self.assertFalse(app_handoff.app_notifications_allowed(state))

    def test_false_when_file_exceeds_byte_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            oversized = (
                b'{"allowed": true, "pad": "'
                + b"a" * app_handoff.MAX_NOTIFICATIONS_BYTES
                + b'"}'
            )
            (state / app_handoff.NOTIFICATIONS_FILE).write_bytes(oversized)
            self.assertFalse(app_handoff.app_notifications_allowed(state))

    def test_false_when_file_is_a_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            target = state / "real.json"
            target.write_bytes(b'{"allowed": true}')
            (state / app_handoff.NOTIFICATIONS_FILE).symlink_to(target)
            self.assertFalse(app_handoff.app_notifications_allowed(state))

    def test_false_on_recursion_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            _write_allowed(state)
            with mock.patch.object(
                app_handoff.json, "loads", side_effect=RecursionError("too deep")
            ):
                self.assertFalse(app_handoff.app_notifications_allowed(state))


class HandoffTests(unittest.TestCase):
    """`handoff` writes `alert-notice.json` and launches `/usr/bin/open -g`."""

    def test_invalid_scheme_raises_before_touching_state(self) -> None:
        run = FakeRun()
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                app_handoff.handoff(Path(tmp), "bad_scheme", "T", "M", run=run)
        self.assertEqual(run.calls, [])

    def test_skipped_when_not_allowed_without_writing_or_running(self) -> None:
        run = FakeRun()
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            _write_allowed(state, {"allowed": False})
            result = app_handoff.handoff(state, "example-app", "T", "M", run=run)
            self.assertIs(result, NotifyResult.SKIPPED)
            self.assertFalse((state / app_handoff.ALERT_NOTICE_FILE).exists())
            self.assertEqual(run.calls, [])

    def test_allowed_writes_notice_and_opens_background_url(self) -> None:
        run = FakeRun()
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            _write_allowed(state)
            environ = {
                "HOME": "/opt/example",
                "DYLD_INSERT_LIBRARIES": "/tmp/evil.dylib",
                "SECRET_TOKEN": "s3cr3t",
            }
            long_msg = "x" * (desktop_notify.BODY_LIMIT + 10)
            result = app_handoff.handoff(
                state,
                "example-app",
                "Hi\nThere",
                long_msg,
                run=run,
                environ=environ,
                timeout_s=4.5,
            )
            self.assertIs(result, NotifyResult.SHOWN)

            notice_path = state / app_handoff.ALERT_NOTICE_FILE
            raw = notice_path.read_bytes()
            self.assertTrue(raw.endswith(b"\n"))
            notice = json.loads(raw.decode("utf-8"))
            self.assertEqual(set(notice), {"id", "title", "message"})
            self.assertEqual(len(notice["id"]), 32)
            self.assertEqual(notice["title"], "Hi\\nThere")
            self.assertEqual(len(notice["message"]), desktop_notify.BODY_LIMIT)
            self.assertTrue(notice["message"].endswith(desktop_notify.ELLIPSIS))

            if sys.platform != "win32":
                mode = stat.S_IMODE(notice_path.lstat().st_mode)
                self.assertEqual(mode, app_handoff.NOTICE_FILE_MODE)

            self.assertEqual(
                run.calls,
                [
                    (
                        ["/usr/bin/open", "-g", "example-app://alert"],
                        4.5,
                        {"HOME": "/opt/example"},
                    )
                ],
            )

    def test_write_os_error_returns_failed_without_running(self) -> None:
        run = FakeRun()
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            _write_allowed(state)
            with mock.patch.object(
                app_handoff.atomic_write,
                "replace_bytes",
                side_effect=OSError("disk full"),
            ):
                result = app_handoff.handoff(state, "example-app", "T", "M", run=run)
            self.assertIs(result, NotifyResult.FAILED)
            self.assertEqual(run.calls, [])

    def test_nonzero_exit_returns_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            _write_allowed(state)
            result = app_handoff.handoff(
                state, "example-app", "T", "M", run=FakeRun(code=1), environ={}
            )
            self.assertIs(result, NotifyResult.FAILED)

    def test_run_os_error_and_timeout_return_failed(self) -> None:
        errors: tuple[BaseException, ...] = (
            OSError("missing open"),
            subprocess.TimeoutExpired(cmd="open", timeout=1.0),
        )
        for error in errors:
            with self.subTest(error=type(error).__name__):
                with tempfile.TemporaryDirectory() as tmp:
                    state = Path(tmp)
                    _write_allowed(state)
                    result = app_handoff.handoff(
                        state,
                        "example-app",
                        "T",
                        "M",
                        run=FakeRun(error=error),
                        environ={},
                    )
                    self.assertIs(result, NotifyResult.FAILED)


class NotifyAppTests(unittest.TestCase):
    """`notify_app` dispatches per platform and validates inputs everywhere."""

    def test_invalid_scheme_raises_on_every_platform(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            for platform in ("darwin", "win32", "linux"):
                with self.subTest(platform=platform):
                    with self.assertRaises(ValueError):
                        app_handoff.notify_app(
                            "T",
                            "B",
                            state=state,
                            scheme="1bad",
                            platform=platform,
                            run=FakeRun(),
                            environ={},
                        )

    def test_invalid_app_id_raises_on_every_platform(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            for platform in ("darwin", "win32", "linux"):
                with self.subTest(platform=platform):
                    with self.assertRaises(ValueError):
                        app_handoff.notify_app(
                            "T",
                            "B",
                            state=state,
                            scheme="example-app",
                            platform=platform,
                            run=FakeRun(),
                            environ={},
                            app_id=" bad",
                        )

    def test_darwin_uses_handoff_and_never_osascript(self) -> None:
        run = FakeRun()
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            skipped = app_handoff.notify_app(
                "T",
                "B",
                state=state,
                scheme="example-app",
                platform="darwin",
                run=run,
                environ={},
            )
            self.assertIs(skipped, NotifyResult.SKIPPED)
            self.assertEqual(run.calls, [])

            _write_allowed(state)
            shown = app_handoff.notify_app(
                "T",
                "B",
                state=state,
                scheme="example-app",
                platform="darwin",
                run=run,
                environ={"HOME": "/opt/example"},
                app_id="local.example.tray",
            )
            self.assertIs(shown, NotifyResult.SHOWN)
            self.assertEqual(
                run.calls,
                [
                    (
                        ["/usr/bin/open", "-g", "example-app://alert"],
                        app_handoff.OPEN_TIMEOUT_S,
                        {"HOME": "/opt/example"},
                    )
                ],
            )

    def test_win32_delegates_to_desktop_notify(self) -> None:
        run = FakeRun()
        with tempfile.TemporaryDirectory() as tmp:
            result = app_handoff.notify_app(
                "T",
                "B",
                state=Path(tmp),
                scheme="example-app",
                platform="win32",
                run=run,
                environ={"SYSTEMROOT": "C:\\Windows"},
                app_id="local.example.tray",
            )
            self.assertIs(result, NotifyResult.SHOWN)
            self.assertEqual(len(run.calls), 1)
            self.assertEqual(
                run.calls[0][2][desktop_notify.APP_ID_VARIABLE], "local.example.tray"
            )

    def test_other_platform_is_unsupported(self) -> None:
        run = FakeRun()
        with tempfile.TemporaryDirectory() as tmp:
            result = app_handoff.notify_app(
                "T",
                "B",
                state=Path(tmp),
                scheme="example-app",
                platform="linux",
                run=run,
                environ={},
            )
            self.assertIs(result, NotifyResult.UNSUPPORTED)
            self.assertEqual(run.calls, [])


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    unittest.main()
