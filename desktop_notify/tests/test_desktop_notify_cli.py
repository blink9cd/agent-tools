#!/usr/bin/env python3
"""CLI tests for the shared desktop notifier (`desktop_notify.main`).

Every test passes a fake runner so no notification is shown and no subprocess runs.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import desktop_notify  # noqa: E402 - import follows the sys.path bootstrap above
from test_desktop_notify import (  # noqa: E402 - import follows the sys.path bootstrap above
    GOLDEN_DARWIN_ARGV,
    FakeRun,
    decoded_script,
)


class MainTests(unittest.TestCase):
    """The CLI prints each platform's argv, or shows one notification."""

    def run_main(
        self, args: list[str], run: FakeRun | None = None
    ) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = desktop_notify.main(args, run=run or FakeRun(), environ={})
        return code, out.getvalue(), err.getvalue()

    def test_print_argv_darwin(self) -> None:
        code, out, _err = self.run_main(
            [
                "--title",
                "Example title",
                "--body",
                "Example body",
                "--platform",
                "darwin",
                "--print-argv",
            ]
        )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"argv": GOLDEN_DARWIN_ARGV, "env": {}})

    def test_print_argv_win32_shows_only_the_added_variables(self) -> None:
        code, out, _err = self.run_main(
            ["--title", "T", "--body", "B", "--platform", "win32", "--print-argv"]
        )
        self.assertEqual(code, 0)
        printed = json.loads(out)
        self.assertEqual(
            sorted(printed["env"]),
            [
                "DESKTOP_NOTIFY_APP_ID",
                "DESKTOP_NOTIFY_BODY",
                "DESKTOP_NOTIFY_TITLE",
                "SYSTEMROOT",
            ],
        )
        self.assertEqual(decoded_script(printed["argv"]), desktop_notify.TOAST_SCRIPT)

    def test_print_argv_unsupported(self) -> None:
        code, out, err = self.run_main(
            [
                "--title",
                "T",
                "--body",
                "B",
                "--platform",
                "linux\x1b[31m\nforged",
                "--print-argv",
            ]
        )
        self.assertEqual((code, out), (1, ""))
        self.assertIn("unsupported", err)
        self.assertNotIn("\x1b", err)
        self.assertEqual(err.count("\n"), 1)

    def test_show_prints_the_result(self) -> None:
        run = FakeRun()
        code, out, _err = self.run_main(
            ["--title", "T", "--body", "B", "--platform", "darwin"], run
        )
        self.assertEqual((code, out.strip()), (0, "shown"))
        self.assertEqual(len(run.calls), 1)

    def test_show_failure_exits_one(self) -> None:
        code, out, _err = self.run_main(
            ["--title", "T", "--body", "B", "--platform", "darwin"], FakeRun(code=2)
        )
        self.assertEqual((code, out.strip()), (1, "failed"))

    def test_print_argv_passes_app_id(self) -> None:
        args = [
            "--title",
            "T",
            "--body",
            "B",
            "--platform",
            "win32",
            "--app-id",
            "local.sourcewarden.tray",
            "--print-argv",
        ]
        code, out, _err = self.run_main(args)
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(out)["env"][desktop_notify.APP_ID_VARIABLE],
            "local.sourcewarden.tray",
        )

    def test_show_passes_app_id(self) -> None:
        run = FakeRun()
        args = [
            "--title",
            "T",
            "--body",
            "B",
            "--platform",
            "win32",
            "--app-id",
            "local.sourcewarden.tray",
        ]
        code, out, _err = self.run_main(args, run)
        self.assertEqual((code, out.strip()), (0, "shown"))
        self.assertEqual(
            run.calls[0][2][desktop_notify.APP_ID_VARIABLE], "local.sourcewarden.tray"
        )

    def test_invalid_app_id_fails_as_usage_error(self) -> None:
        err = io.StringIO()
        args = [
            "--title",
            "T",
            "--body",
            "B",
            "--platform",
            "win32",
            "--app-id",
            " bad",
        ]
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            desktop_notify.main(args, run=FakeRun(), environ={})
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("--app-id", err.getvalue())


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    unittest.main()
