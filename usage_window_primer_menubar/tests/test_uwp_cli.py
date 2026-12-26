"""Tests for `uwp_cli`: argument pairing, mode dispatch, and exit codes."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _uwp_fixtures as fx
import launchd_agent
import menubar
import uwp_switch

PRIMER_LABEL = "local.usage-window-primer"


class CliCase(unittest.TestCase):
    """A fresh fake kit per test, running `menubar.main` against its host."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)

    def run_main(self, *argv: str) -> int:
        with contextlib.redirect_stderr(io.StringIO()):
            return menubar.main(list(argv), host=self.kit.host)


class PairingTest(CliCase):
    """Verify invalid option/mode combinations exit 2 with one ERROR line."""

    def _refused(self, *argv: str, said: str) -> None:
        self.assertEqual(self.run_main(*argv), 2)
        self.assertEqual(self.kit.err.getvalue().count("ERROR:"), 1)
        self.assertIn(said, self.kit.err.getvalue())
        self.assertEqual(self.kit.log, [])

    def test_out_dir_without_build(self) -> None:
        self._refused("--mode", "status", "--out-dir", "x", said="--out-dir")

    def test_sign_without_build(self) -> None:
        self._refused("--mode", "version", "--sign", said="--sign")

    def test_no_sign_without_build(self) -> None:
        self._refused("--mode", "version", "--no-sign", said="--sign")

    def test_portable_flags_without_build(self) -> None:
        self._refused(
            "--mode",
            "version",
            "--portable-formula",
            "agent-tools",
            said="--portable-formula",
        )
        self.kit.err.truncate(0)
        self.kit.err.seek(0)
        self._refused(
            "--mode", "version", "--secure-timestamp", said="--secure-timestamp"
        )
        self.kit.err.truncate(0)
        self.kit.err.seek(0)
        self._refused(
            "--mode",
            "version",
            "--notarize-profile",
            "prof",
            said="--notarize-profile",
        )

    def test_notarize_profile_requires_sign_and_secure_timestamp(self) -> None:
        self._refused(
            "--mode",
            "build",
            "--out-dir",
            str(self.kit.home / "out"),
            "--no-sign",
            "--secure-timestamp",
            "--notarize-profile",
            "prof",
            said="--notarize-profile",
        )
        self.kit.err.truncate(0)
        self.kit.err.seek(0)
        self._refused(
            "--mode",
            "build",
            "--out-dir",
            str(self.kit.home / "out"),
            "--notarize-profile",
            "prof",
            said="--notarize-profile",
        )

    def test_build_needs_out_dir(self) -> None:
        self._refused("--mode", "build", said="--mode build needs --out-dir")

    def test_state_without_switch(self) -> None:
        self._refused("--mode", "enable", "--state", "on", said="--state")

    def test_switch_needs_state(self) -> None:
        self._refused("--mode", "switch", said="--mode switch needs --state")

    def test_label_without_switch(self) -> None:
        self._refused("--mode", "status", "--label", PRIMER_LABEL, said="--label")

    def test_format_without_status(self) -> None:
        self._refused("--mode", "version", "--format", "json", said="--format json")

    def test_mode_is_required(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            menubar.main([], host=self.kit.host)

    def test_refusal_without_host_prints_on_stderr(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()) as shown:
            code = menubar.main(["--mode", "build"])
        self.assertEqual(code, 2)
        self.assertEqual(shown.getvalue(), "ERROR: --mode build needs --out-dir\n")


class VersionAndBuildTest(CliCase):
    """Verify `version` and `build` modes."""

    def test_version_prints_layout_version(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(self.run_main("--mode", "version"), 0)
        self.assertEqual(shown.getvalue().strip(), self.kit.layout.version)

    def test_build_portable_notarized_dispatches_options(self) -> None:
        out = self.kit.home / "portable-out"
        with mock.patch("uwp_bundle.run_build", return_value=0) as mocked:
            rc = self.run_main(
                "--mode",
                "build",
                "--out-dir",
                str(out),
                "--portable-formula",
                "agent-tools",
                "--secure-timestamp",
                "--notarize-profile",
                "release-profile",
            )
        self.assertEqual(rc, 0)
        mocked.assert_called_once()
        self.assertEqual(mocked.call_args.kwargs["portable_formula"], "agent-tools")
        self.assertTrue(mocked.call_args.kwargs["secure_timestamp"])
        self.assertEqual(mocked.call_args.kwargs["notarize_profile"], "release-profile")

    def test_signing_config_is_for_build_only(self) -> None:
        self.assertEqual(
            self.run_main("--mode", "version", "--signing-config", "release.toml"), 2
        )

    @unittest.skipIf(
        sys.platform == "win32", "building a macOS .app bundle needs POSIX"
    )
    def test_signing_config_names_the_identity_the_build_signs_with(self) -> None:
        self.kit.write_identity()
        release = self.kit.home / "release-signing.toml"
        release.write_bytes(b'identity = "Example Release Identity"\n')
        out = str(self.kit.home / "release-out")
        argv = ["--mode", "build", "--out-dir", out, "--signing-config", str(release)]
        self.assertEqual(self.run_main(*argv), 0, self.kit.err.getvalue())
        (sign,) = [call for call in self.kit.tools.calls if "--sign" in call]
        self.assertIn("Example Release Identity", sign)

    @unittest.skipIf(
        sys.platform == "win32", "building a macOS .app bundle needs POSIX"
    )
    def test_build_defaults_to_signed(self) -> None:
        self.kit.write_identity()
        out = self.kit.home / "built"
        self.assertEqual(self.run_main("--mode", "build", "--out-dir", str(out)), 0)
        self.assertTrue([c for c in self.kit.tools.calls if c[0] == "codesign"])

    @unittest.skipIf(
        sys.platform == "win32", "building a macOS .app bundle needs POSIX"
    )
    def test_build_no_sign_skips_codesign(self) -> None:
        out = self.kit.home / "built"
        self.assertEqual(
            self.run_main("--mode", "build", "--out-dir", str(out), "--no-sign"), 0
        )
        self.assertIn("built ", self.kit.out.getvalue())
        self.assertFalse([c for c in self.kit.tools.calls if c[0] == "codesign"])

    def test_refused_build_is_exit_2(self) -> None:
        self.kit.paths.signing_config.parent.mkdir(parents=True, exist_ok=True)
        self.kit.paths.signing_config.write_text(
            "not toml = [\n", encoding="utf-8", newline="\n"
        )
        self.assertEqual(
            self.run_main("--mode", "build", "--out-dir", str(self.kit.home), "--sign"),
            2,
        )
        self.assertIn("ERROR:", self.kit.err.getvalue())

    def test_failing_build_is_exit_1(self) -> None:
        self.kit.tools.build_rc = 1
        out = self.kit.home / "built"
        self.assertEqual(
            self.run_main("--mode", "build", "--out-dir", str(out), "--no-sign"), 1
        )
        self.assertIn("ERROR:", self.kit.err.getvalue())


class InstallAndStatusModesTest(CliCase):
    """Verify `install`, `uninstall`, and `status` through `main`."""

    @unittest.skipIf(sys.platform == "win32", "installing a macOS tray needs POSIX")
    def test_install_runs_install(self) -> None:
        self.kit.write_identity()
        self.assertEqual(self.run_main("--mode", "install"), 0)
        document = json.loads(self.kit.settings_text())
        self.assertEqual(document["python"], menubar.INTERPRETER)
        self.assertTrue(self.kit.paths.launch_agent_plist.is_file())

    def test_install_in_linked_worktree_is_exit_2(self) -> None:
        self.kit.write_identity()
        self.kit.tools.git_dir = ".git/worktrees/x"
        self.assertEqual(self.run_main("--mode", "install"), 2)
        self.assertIn("ERROR:", self.kit.err.getvalue())

    def test_failing_build_during_install_is_exit_1(self) -> None:
        self.kit.write_identity()
        self.kit.tools.build_rc = 1
        self.assertEqual(self.run_main("--mode", "install"), 1)
        self.assertIn("ERROR:", self.kit.err.getvalue())

    def test_uninstall_removes_agent(self) -> None:
        self.kit.put_app()
        self.assertEqual(self.run_main("--mode", "uninstall"), 0)
        self.assertFalse(self.kit.paths.launch_agent_plist.exists())

    def test_status_table_and_json(self) -> None:
        self.kit.put_app()
        self.assertEqual(self.run_main("--mode", "status"), 0)
        self.assertIn("healthy", self.kit.out.getvalue().splitlines()[0])

        self.kit.out.seek(0)
        self.kit.out.truncate(0)
        self.assertEqual(self.run_main("--mode", "status", "--format", "json"), 0)
        doc = json.loads(self.kit.out.getvalue())
        self.assertEqual(doc["verdict"], "healthy")


class SwitchModesTest(CliCase):
    """Verify `switch`, `enable`, and `disable` through `main`."""

    def test_switch_off_and_on_without_label(self) -> None:
        self.kit.put_plist(PRIMER_LABEL)
        self.assertEqual(self.run_main("--mode", "switch", "--state", "off"), 0)
        self.assertEqual(self.run_main("--mode", "switch", "--state", "on"), 0)
        self.assertEqual(
            self.kit.out.getvalue(),
            f"{uwp_switch.SWITCH_TOOL}: switched off {PRIMER_LABEL}\n"
            f"{uwp_switch.SWITCH_TOOL}: switched on {PRIMER_LABEL}\n",
        )

    def test_switch_with_wrong_label_exits_2(self) -> None:
        self.kit.put_plist("local.other")
        self.assertEqual(
            self.run_main(
                "--mode", "switch", "--state", "off", "--label", "local.other"
            ),
            2,
        )
        self.assertTrue(
            self.kit.out.getvalue().startswith(
                f"{uwp_switch.SWITCH_TOOL}: could not switch off: "
            )
        )

    def test_enable_and_disable_switch_own_agent(self) -> None:
        self.kit.put_app()
        self.assertEqual(self.run_main("--mode", "disable"), 0)
        self.assertEqual(self.run_main("--mode", "enable"), 0)
        self.assertEqual(
            self.kit.out.getvalue(),
            f"{uwp_switch.SWITCH_TOOL}: switched off\n"
            f"{uwp_switch.SWITCH_TOOL}: switched on\n",
        )

    def test_unbuilt_host_in_switch_prints_could_not_line(self) -> None:
        def broken() -> object:
            raise OSError("no launchctl")

        shown = io.StringIO()
        with (
            mock.patch.object(menubar, "real_host", broken),
            contextlib.redirect_stdout(shown),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            code = menubar.main(["--mode", "disable"])
        self.assertEqual(code, 2)
        self.assertEqual(
            shown.getvalue(),
            f"{uwp_switch.SWITCH_TOOL}: could not switch off: no launchctl\n",
        )


class ScriptTest(unittest.TestCase):
    """Verify `menubar.py` runs standalone from an unrelated working directory."""

    def test_script_runs_alone_from_another_folder(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            done = launchd_agent.run_bounded(
                [
                    sys.executable,
                    "-I",
                    str(menubar.ENTRY_SCRIPT),
                    "--mode",
                    "version",
                ],
                timeout=60,
                cwd=Path(folder),
            )
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertEqual(done.stdout.strip(), "0.1.0")

    def test_build_parser_uses_unset_hiding_formatter(self) -> None:
        parser = menubar.build_parser()
        with (
            contextlib.redirect_stdout(io.StringIO()) as shown,
            self.assertRaises(SystemExit),
        ):
            parser.parse_args(["--help"])
        self.assertIn("Prerequisites:", shown.getvalue())


if __name__ == "__main__":
    unittest.main()
