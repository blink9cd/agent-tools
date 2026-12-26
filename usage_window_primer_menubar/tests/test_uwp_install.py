"""Tests for `uwp_install`: settings document, install refusals, and uninstall."""

from __future__ import annotations

import json
import plistlib
import stat
import sys
import unittest
from pathlib import Path

import _uwp_fixtures as fx
import mk_bundle
import uwp_install

SCRIPT = Path("/checkout/usage_window_primer_menubar/menubar.py")
PYTHON = "/venv/bin/python3"


class SettingsTest(unittest.TestCase):
    """Verify settings document schema, path derivation, and serialization."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)

    def test_the_document_holds_the_contract_keys(self) -> None:
        home = self.kit.home
        document = uwp_install.settings_document(self.kit.layout, home, PYTHON, SCRIPT)
        state = home / ".usage_window_primer"
        self.assertEqual(
            document,
            {
                "format": 1,
                "python": PYTHON,
                "menubar": str(SCRIPT),
                "primer_script": str(
                    Path("/checkout/usage_window_primer/usage_window_primer.py")
                ),
                "state_dir": str(state),
                "status_html": str(state / "status.html"),
                "log_file": str(state / "usage_window_primer.log"),
                "primer_label": "local.usage-window-primer",
            },
        )

    def test_primer_script_path_sits_in_sibling_folder(self) -> None:
        self.assertEqual(
            uwp_install.primer_script_path(SCRIPT),
            Path("/checkout/usage_window_primer/usage_window_primer.py"),
        )

    def test_document_bytes_are_sorted_json_with_one_newline(self) -> None:
        data = uwp_install.document_bytes({"b": 1, "a": [2]})
        self.assertEqual(data, b'{\n  "a": [\n    2\n  ],\n  "b": 1\n}\n')


@unittest.skipIf(sys.platform == "win32", "installing a macOS tray needs POSIX")
class InstallTest(unittest.TestCase):
    """Verify install writes settings and plist and refuses bad state."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_identity()

    def _install(self, python: str | None = None) -> int:
        chosen = str(self.kit.python) if python is None else python
        return uwp_install.install(self.kit.host, self.kit.layout, chosen)

    def _nothing_written(self) -> None:
        self.assertFalse(self.kit.paths.settings_file.exists())
        self.assertFalse(self.kit.paths.launch_agent_plist.exists())
        self.assertNotIn("bootstrap", self.kit.log)

    def _environment(self) -> dict[str, str]:
        plist = plistlib.loads(self.kit.paths.launch_agent_plist.read_bytes())
        return plist.get("EnvironmentVariables", {})

    def test_install_writes_the_settings_document(self) -> None:
        self.assertEqual(self._install(), 0)
        script = self.kit.host.script.resolve()
        expected = uwp_install.settings_document(
            self.kit.layout, self.kit.home, str(self.kit.python), script
        )
        self.assertEqual(json.loads(self.kit.settings_text()), expected)
        self.assertEqual(expected["primer_script"], str(self.kit.primer_script))
        self.assertEqual(expected["menubar"], str(script))

    def test_the_settings_are_mode_0600(self) -> None:
        self._install()
        mode = stat.S_IMODE(self.kit.paths.settings_file.stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_the_agent_runs_the_bundle_executable_directly(self) -> None:
        self._install()
        plist = plistlib.loads(self.kit.paths.launch_agent_plist.read_bytes())
        executable = mk_bundle.bundle_executable(
            self.kit.paths.app_bundle, self.kit.layout
        )
        self.assertEqual(plist["ProgramArguments"], [str(executable)])
        self.assertEqual(self.kit.log.count("bootstrap"), 1)

    def test_a_non_routing_fstab_leaves_the_agent_without_tmpdir(self) -> None:
        self._install()
        self.assertNotIn("TMPDIR", self._environment())

    def test_install_says_the_app_runs(self) -> None:
        self._install()
        self.assertIn("loaded it under launchd", self.kit.out.getvalue())

    def test_a_linked_worktree_is_refused_before_anything_is_written(self) -> None:
        self.kit.tools.git_dir = ".git/worktrees/x"
        with self.assertRaisesRegex(mk_bundle.Refused, "linked git worktree"):
            self._install()
        self._nothing_written()

    def test_the_worktree_refusal_comes_ahead_of_the_trays_own(self) -> None:
        self.kit.tools.git_dir = ".git/worktrees/x"
        self.kit.primer_script.unlink()
        with self.assertRaisesRegex(mk_bundle.Refused, "linked git worktree"):
            self._install(python="python3")

    def test_a_relative_interpreter_is_refused_before_anything_is_written(
        self,
    ) -> None:
        with self.assertRaisesRegex(mk_bundle.Refused, "not an absolute path"):
            self._install(python="python3")
        self._nothing_written()

    def test_a_checkout_without_primer_script_is_refused_before_anything_is_written(
        self,
    ) -> None:
        self.kit.primer_script.unlink()
        with self.assertRaisesRegex(
            mk_bundle.Refused, "usage_window_primer.py is missing"
        ):
            self._install()
        self._nothing_written()

    @unittest.skipIf(sys.platform == "win32", "installing a macOS tray needs POSIX")
    def test_missing_signing_setting_falls_back_to_adhoc_with_warning(self) -> None:
        self.kit.paths.signing_config.unlink()
        self.assertEqual(self._install(), 0)
        (sign_call,) = [call for call in self.kit.tools.calls if "--sign" in call]
        self.assertEqual(sign_call[sign_call.index("--sign") + 1], "-")
        self.assertIn("ad-hoc", self.kit.err.getvalue())

    def test_a_malformed_signing_setting_is_refused_before_anything_is_written(
        self,
    ) -> None:
        self.kit.paths.signing_config.write_text(
            "not toml = [\n", encoding="utf-8", newline="\n"
        )
        with self.assertRaises(mk_bundle.Refused):
            self._install()
        self._nothing_written()

    def test_a_link_in_the_settings_place_is_refused(self) -> None:
        self.kit.paths.settings_file.parent.mkdir(parents=True)
        self.kit.paths.settings_file.symlink_to(self.kit.home / "elsewhere")
        with self.assertRaises(mk_bundle.Refused):
            self._install()
        self.assertFalse(self.kit.paths.launch_agent_plist.exists())


class UninstallTest(unittest.TestCase):
    """Verify uninstall removes the plist and keeps the app and settings."""

    def test_uninstall_removes_the_agent_and_keeps_the_app_and_settings(self) -> None:
        kit = fx.make_kit(self)
        kit.put_app()
        uwp_install.uninstall(kit.host, kit.layout)
        self.assertFalse(kit.paths.launch_agent_plist.exists())
        self.assertTrue(kit.executable().is_file())
        self.assertTrue(kit.paths.settings_file.is_file())
        self.assertEqual(kit.launchd.loaded, set())


if __name__ == "__main__":
    unittest.main()
