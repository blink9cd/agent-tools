#!/usr/bin/env python3
"""Tests for the shared desktop notifier: each platform's argv, its failures, and the CLI.

Every test passes a fake runner, so no test ever shows a notification or starts a
process; `real_run` is the one real seam and is excluded from coverage.
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import subprocess
import sys
import unicodedata
import unittest
from collections.abc import Mapping, Sequence
from pathlib import Path
from unittest import mock

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

# A deterministic profile, loaded before the first @given: a fixed example sequence keeps a
# run reproducible, and no deadline keeps a loaded machine's timing from failing it.
settings.register_profile(
    "deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import desktop_notify  # noqa: E402 - import follows the sys.path bootstrap above
from desktop_notify import NotifyResult  # noqa: E402 - import follows the sys.path bootstrap above

#: What darwin runs for a plain title and body, written out by hand rather than derived.
GOLDEN_DARWIN_ARGV = [
    "/usr/bin/osascript",
    "-e",
    "on run argv",
    "-e",
    "display notification (item 2 of argv) with title (item 1 of argv)",
    "-e",
    "end run",
    "--",
    "Example title",
    "Example body",
]
INJECTION = '"; Remove-Item x; "'
HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


class FakeRun:
    """A runner that records each call and answers with a fixed exit or raises."""

    def __init__(self, code: int = 0, error: BaseException | None = None) -> None:
        """Answer every call with `code`, or raise `error` when one is given."""
        self.code = code
        self.error = error
        self.calls: list[tuple[list[str], float, dict[str, str]]] = []

    def __call__(
        self, argv: Sequence[str], timeout: float, env: Mapping[str, str]
    ) -> int:
        """Record the call, then raise or return the fixed exit code."""
        self.calls.append((list(argv), timeout, dict(env)))
        if self.error is not None:
            raise self.error
        return self.code


def decoded_script(argv: Sequence[str]) -> str:
    """The script an argv's `-EncodedCommand` value carries, decoded from UTF-16LE."""
    encoded = argv[argv.index("-EncodedCommand") + 1]
    return base64.b64decode(encoded).decode("utf-16-le")


class SafeTextTests(unittest.TestCase):
    """`safe_text` escapes hidden characters and cuts long text with an ellipsis."""

    def test_short_text_is_unchanged(self) -> None:
        self.assertEqual(desktop_notify.safe_text("plain words", 20), "plain words")

    def test_text_at_the_limit_is_unchanged(self) -> None:
        self.assertEqual(desktop_notify.safe_text("abcde", 5), "abcde")

    def test_long_text_is_cut_with_an_ellipsis(self) -> None:
        cut = desktop_notify.safe_text("abcdefghij", 5)
        self.assertEqual(cut, "abcd" + desktop_notify.ELLIPSIS)
        self.assertEqual(len(cut), 5)

    def test_control_characters_are_escaped(self) -> None:
        self.assertEqual(desktop_notify.safe_text("a\nb\x00c", 40), "a\\nb\\x00c")

    def test_lone_surrogate_is_escaped(self) -> None:
        self.assertEqual(desktop_notify.safe_text("x\udc80", 40), "x\\udc80")

    def test_limit_below_one_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            desktop_notify.safe_text("abc", 0)

    @given(text=st.text(), limit=st.integers(min_value=1, max_value=300))
    def test_fuzz_safe_text(self, text: str, limit: int) -> None:
        shown = desktop_notify.safe_text(text, limit)
        self.assertLessEqual(len(shown), limit)
        for char in shown:
            self.assertNotIn(unicodedata.category(char), HIDDEN_CATEGORIES)


class ValidateAppIdTests(unittest.TestCase):
    """`validate_app_id` accepts valid AUMIDs and rejects empty, overlong, or hidden chars."""

    def test_valid_app_ids_are_returned_unchanged(self) -> None:
        self.assertEqual(
            desktop_notify.validate_app_id("local.sourcewarden.tray"),
            "local.sourcewarden.tray",
        )
        max_len_id = "a" * desktop_notify.MAX_APP_ID_LENGTH
        self.assertEqual(desktop_notify.validate_app_id(max_len_id), max_len_id)

    def test_invalid_app_ids_raise_value_error(self) -> None:
        invalid_ids = (
            "",
            " ",
            " local.app",
            "local.app ",
            "local.app\n",
            "a" * (desktop_notify.MAX_APP_ID_LENGTH + 1),
            "local\x00app",
            "local\napp",
            "local\u200bapp",
            "local\udc80app",
            "local\u2028app",
            "local\u2029app",
        )
        for bad in invalid_ids:
            with self.subTest(app_id=bad):
                with self.assertRaises(ValueError):
                    desktop_notify.validate_app_id(bad)


class DarwinTests(unittest.TestCase):
    """darwin runs osascript with the text as argv items after `--`."""

    def test_argv_equals_the_golden_argv(self) -> None:
        built = desktop_notify.notify_argv(
            "Example title",
            "Example body",
            platform="darwin",
            environ={"HOME": "/opt/example", "SECRET_TOKEN": "s3cr3t"},
        )
        assert built is not None
        argv, env = built
        self.assertEqual(argv, GOLDEN_DARWIN_ARGV)
        self.assertEqual(env, {"HOME": "/opt/example"})

    def test_env_is_a_copy_and_strips_non_allowlisted_vars(self) -> None:
        environ = {
            "HOME": "/opt/example",
            "DYLD_INSERT_LIBRARIES": "/tmp/evil.dylib",
            "SECRET_TOKEN": "s3cr3t",
        }
        built = desktop_notify.notify_argv("t", "b", platform="darwin", environ=environ)
        assert built is not None
        built[1]["B"] = "2"
        self.assertEqual(environ["HOME"], "/opt/example")
        self.assertNotIn("SECRET_TOKEN", built[1])
        self.assertNotIn("DYLD_INSERT_LIBRARIES", built[1])

    def test_text_is_made_safe_and_bounded(self) -> None:
        long_body = "y" * (desktop_notify.BODY_LIMIT + 10)
        built = desktop_notify.notify_argv(
            "-t\n", long_body, platform="darwin", environ={}
        )
        assert built is not None
        argv = built[0]
        self.assertEqual(argv[-2], "-t\\n")
        self.assertEqual(len(argv[-1]), desktop_notify.BODY_LIMIT)
        self.assertTrue(argv[-1].endswith(desktop_notify.ELLIPSIS))

    def test_valid_app_id_is_ignored_on_darwin(self) -> None:
        built = desktop_notify.notify_argv(
            "Example title",
            "Example body",
            platform="darwin",
            environ={},
            app_id="local.sourcewarden.tray",
        )
        assert built is not None
        self.assertEqual(built, (GOLDEN_DARWIN_ARGV, {}))

    def test_invalid_app_id_still_raises_on_darwin(self) -> None:
        with self.assertRaises(ValueError):
            desktop_notify.notify_argv(
                "t", "b", platform="darwin", environ={}, app_id=" bad"
            )


class Win32Tests(unittest.TestCase):
    """win32 runs a constant encoded PowerShell script; the text travels only in env."""

    def build(
        self,
        title: str = "T",
        body: str = "B",
        environ: Mapping[str, str] | None = None,
        app_id: str | None = None,
    ) -> tuple[list[str], dict[str, str]]:
        built = desktop_notify.notify_argv(
            title,
            body,
            platform="win32",
            environ={"SYSTEMROOT": "D:\\Win"} if environ is None else environ,
            app_id=app_id,
        )
        assert built is not None
        return built

    def test_argv_shape(self) -> None:
        argv, _env = self.build()
        self.assertEqual(
            argv[:-1],
            [
                "D:\\Win\\System32\\WindowsPowerShell\\v1.0\\powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-EncodedCommand",
            ],
        )

    def test_argv_decodes_back_to_the_toast_script(self) -> None:
        argv, _env = self.build()
        self.assertEqual(decoded_script(argv), desktop_notify.TOAST_SCRIPT)

    def test_text_travels_only_in_the_environment(self) -> None:
        argv, env = self.build(title=INJECTION, body=INJECTION)
        self.assertFalse(any("Remove-Item" in item for item in argv))
        self.assertNotIn("Remove-Item", decoded_script(argv))
        self.assertEqual(env["DESKTOP_NOTIFY_TITLE"], INJECTION)
        self.assertEqual(env["DESKTOP_NOTIFY_BODY"], INJECTION)
        self.assertEqual(env["DESKTOP_NOTIFY_APP_ID"], desktop_notify.DEFAULT_APP_ID)

    def test_env_keeps_allowlisted_values_and_strips_others(self) -> None:
        environ = {
            "SYSTEMROOT": "C:\\Windows",
            "TEMP": "C:\\Temp",
            "SECRET_TOKEN": "s3cr3t",
        }
        _argv, env = self.build(environ=environ)
        self.assertEqual(env["TEMP"], "C:\\Temp")
        self.assertNotIn("SECRET_TOKEN", env)
        self.assertEqual(
            environ,
            {"SYSTEMROOT": "C:\\Windows", "TEMP": "C:\\Temp", "SECRET_TOKEN": "s3cr3t"},
        )

    def test_script_builds_text_nodes_and_shows_through_the_notifier(self) -> None:
        script = desktop_notify.TOAST_SCRIPT
        self.assertIn("ToastText02", script)
        self.assertIn("CreateTextNode", script)
        self.assertIn("CreateToastNotifier", script)
        self.assertIn("$env:DESKTOP_NOTIFY_TITLE", script)

    def test_powershell_path_falls_back_on_a_missing_root(self) -> None:
        argv, _env = self.build(environ={})
        self.assertEqual(
            argv[0], "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"
        )

    def test_powershell_path_falls_back_on_a_relative_unc_traversal_or_control_root(
        self,
    ) -> None:
        for root in (
            "Windows",
            "\\\\server\\share\\Windows",
            "\\Windows",
            "C:\\Windows\\..\\Evil",
            "C:\\Windows\nEvil",
        ):
            with self.subTest(root=root):
                path = desktop_notify.powershell_path({"SYSTEMROOT": root})
                self.assertTrue(path.startswith("C:\\Windows\\System32\\"))

    def test_hidden_or_surrogate_systemroot_falls_back_and_prints_strict_utf8(
        self,
    ) -> None:
        for root in ("C:\\\udc80", "C:\\Windows\u202e"):
            with self.subTest(root=root):
                self.assertEqual(
                    str(desktop_notify.system_root({"SYSTEMROOT": root})),
                    desktop_notify.SYSTEM_ROOT_FALLBACK,
                )
                buf = io.BytesIO()
                strict_out = io.TextIOWrapper(buf, encoding="utf-8", errors="strict")
                with contextlib.redirect_stdout(strict_out):
                    code = desktop_notify.main(
                        [
                            "--title",
                            "T",
                            "--body",
                            "B",
                            "--platform",
                            "win32",
                            "--print-argv",
                        ],
                        environ={"SYSTEMROOT": root},
                    )
                strict_out.flush()
                self.assertEqual(code, 0)
                payload = json.loads(buf.getvalue().decode("utf-8"))
                self.assertTrue(
                    payload["argv"][0].startswith(
                        f"{desktop_notify.SYSTEM_ROOT_FALLBACK}\\System32\\"
                    )
                )
                self.assertEqual(
                    payload["env"][desktop_notify.SYSTEM_ROOT_VARIABLE],
                    desktop_notify.SYSTEM_ROOT_FALLBACK,
                )

    def test_child_env_gets_the_fallback_root_when_the_caller_has_none(self) -> None:
        _argv, env = self.build(environ={"TEMP": "C:\\Temp"})
        self.assertEqual(env["SYSTEMROOT"], "C:\\Windows")
        self.assertEqual(env["TEMP"], "C:\\Temp")

    def test_child_env_deduplicates_mixed_case_systemroot_and_notify_vars(self) -> None:
        environ = {
            "SystemRoot": "D:\\Win",
            "SYSTEMROOT": "E:\\Other",
            "desktop_notify_title": "stale",
            "Desktop_Notify_Body": "stale",
            "desktop_notify_app_id": "stale",
        }
        _argv, env = self.build(title="FreshT", body="FreshB", environ=environ)
        root_keys = [k for k in env if k.upper() == "SYSTEMROOT"]
        self.assertEqual(len(root_keys), 1)
        title_keys = [k for k in env if k.upper() == "DESKTOP_NOTIFY_TITLE"]
        self.assertEqual(title_keys, ["DESKTOP_NOTIFY_TITLE"])
        self.assertEqual(env["DESKTOP_NOTIFY_TITLE"], "FreshT")

    def test_child_env_keeps_a_valid_caller_root_in_its_own_case(self) -> None:
        argv, env = self.build(environ={"SystemRoot": "D:\\Win"})
        self.assertEqual(env["SystemRoot"], "D:\\Win")
        self.assertNotIn("SYSTEMROOT", env)
        self.assertTrue(argv[0].startswith("D:\\Win\\System32\\"))

    def test_child_env_replaces_an_unusable_caller_root(self) -> None:
        _argv, env = self.build(environ={"SystemRoot": "\\\\server\\share\\Windows"})
        self.assertNotIn("SystemRoot", env)
        self.assertEqual(env["SYSTEMROOT"], "C:\\Windows")

    def test_system_root_reads_any_case_and_falls_back(self) -> None:
        self.assertEqual(
            str(desktop_notify.system_root({"systemroot": "E:\\Windows"})),
            "E:\\Windows",
        )
        self.assertEqual(str(desktop_notify.system_root({})), "C:\\Windows")

    def test_darwin_env_gets_no_root(self) -> None:
        built = desktop_notify.notify_argv("t", "b", platform="darwin", environ={})
        assert built is not None
        self.assertNotIn("SYSTEMROOT", built[1])

    def test_app_id_override_sets_env_variable(self) -> None:
        _argv, env = self.build(app_id="local.sourcewarden.tray")
        self.assertEqual(env[desktop_notify.APP_ID_VARIABLE], "local.sourcewarden.tray")

    def test_app_id_none_uses_default(self) -> None:
        _argv, env = self.build(app_id=None)
        self.assertEqual(
            env[desktop_notify.APP_ID_VARIABLE], desktop_notify.DEFAULT_APP_ID
        )

    def test_invalid_app_id_raises_on_win32(self) -> None:
        with self.assertRaises(ValueError):
            self.build(app_id="local\x00app")


class NotifyTests(unittest.TestCase):
    """`notify` runs the argv once and reads the answer; it never raises for a failure."""

    def test_darwin_success_is_shown(self) -> None:
        run = FakeRun()
        result = desktop_notify.notify(
            "Example title", "Example body", platform="darwin", run=run, environ={}
        )
        self.assertIs(result, NotifyResult.SHOWN)
        self.assertEqual(run.calls, [(GOLDEN_DARWIN_ARGV, 15.0, {})])

    def test_timeout_is_passed_through(self) -> None:
        run = FakeRun()
        desktop_notify.notify(
            "t", "b", platform="win32", run=run, environ={}, timeout_s=3.0
        )
        self.assertEqual(run.calls[0][1], 3.0)

    def test_linux_is_unsupported_and_runs_nothing(self) -> None:
        run = FakeRun()
        result = desktop_notify.notify(
            "t",
            "b",
            platform="linux",
            run=run,
            environ={},
            app_id="local.sourcewarden.tray",
        )
        self.assertIs(result, NotifyResult.UNSUPPORTED)
        self.assertEqual(run.calls, [])
        self.assertIsNone(
            desktop_notify.notify_argv("t", "b", platform="linux", environ={})
        )

    def test_invalid_app_id_still_raises_on_linux(self) -> None:
        with self.assertRaises(ValueError):
            desktop_notify.notify_argv(
                "t", "b", platform="linux", environ={}, app_id=""
            )

    def test_app_id_is_forwarded_to_runner_env(self) -> None:
        run = FakeRun()
        result = desktop_notify.notify(
            "t",
            "b",
            platform="win32",
            run=run,
            environ={},
            app_id="local.sourcewarden.tray",
        )
        self.assertIs(result, NotifyResult.SHOWN)
        self.assertEqual(
            run.calls[0][2][desktop_notify.APP_ID_VARIABLE], "local.sourcewarden.tray"
        )

    def test_nonzero_exit_is_failed(self) -> None:
        result = desktop_notify.notify(
            "t", "b", platform="win32", run=FakeRun(code=1), environ={}
        )
        self.assertIs(result, NotifyResult.FAILED)

    def test_timeout_is_failed(self) -> None:
        run = FakeRun(error=subprocess.TimeoutExpired(cmd="x", timeout=1.0))
        result = desktop_notify.notify("t", "b", platform="darwin", run=run, environ={})
        self.assertIs(result, NotifyResult.FAILED)

    def test_os_error_is_failed(self) -> None:
        run = FakeRun(error=OSError("no such file"))
        result = desktop_notify.notify("t", "b", platform="win32", run=run, environ={})
        self.assertIs(result, NotifyResult.FAILED)

    def test_help_escapes_lone_surrogate_prog_on_strict_utf8_stdout(self) -> None:
        buf = io.BytesIO()
        strict_out = io.TextIOWrapper(buf, encoding="utf-8", errors="strict")
        with (
            mock.patch.object(sys, "argv", ["/opt/bin/bad\udc80.py"]),
            contextlib.redirect_stdout(strict_out),
            self.assertRaises(SystemExit) as caught,
        ):
            desktop_notify.build_parser().parse_args(["--help"])
        strict_out.flush()
        self.assertEqual(caught.exception.code, 0)
        self.assertIn("bad\\udc80.py", buf.getvalue().decode("utf-8"))


def load_tests(
    loader: unittest.TestLoader, standard_tests: unittest.TestSuite, pattern: str | None
) -> unittest.TestSuite:
    """Fold the sibling ``tests/`` suites into ``test_desktop_notify``."""
    suite_dir = _HERE / "tests"
    standard_tests.addTests(
        loader.discover(str(suite_dir), top_level_dir=str(suite_dir))
    )
    return standard_tests


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    unittest.main()
