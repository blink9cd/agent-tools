"""Tests for `uwp_layout`: the layout contract, declared extras, and derived paths."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import _uwp_fixtures as fx  # noqa: F401 - puts src/ and the shared libraries on sys.path
import atomic_write
import mk_layout
import uwp_layout

#: The contract's base layout values.
BASE_VALUES = {
    "version": "0.1.0",
    "bundle_id": "local.usage-window-primer.menubar",
    "launchd_label": "local.usage-window-primer.menubar",
    "display_name": "Usage Window Primer",
    "app_name": "Usage Window Primer.app",
    "executable": "usage-window-primer-menubar",
    "data_dir": "Library/Application Support/usage-window-primer-menubar",
    "app_dir": "Applications",
    "settings_file": (
        "Library/Application Support/usage-window-primer-menubar/settings.json"
    ),
    "signing_config": ".config/swift_gate/signing.toml",
    "launch_agents_dir": "Library/LaunchAgents",
}


class LayoutTest(unittest.TestCase):
    """Verify the committed layout.json and helper accessors."""

    def setUp(self) -> None:
        self.layout = uwp_layout.load_layout()

    def test_the_base_keys_hold_the_contract_values(self) -> None:
        found = {key: getattr(self.layout, key) for key in BASE_VALUES}
        self.assertEqual(found, BASE_VALUES)

    def test_extras_hold_primer_label_and_state_dir(self) -> None:
        self.assertEqual(
            dict(self.layout.extras),
            {
                "primer_label": "local.usage-window-primer",
                "state_dir": ".usage_window_primer",
            },
        )
        self.assertEqual(
            uwp_layout.primer_label(self.layout), "local.usage-window-primer"
        )

    def test_state_dir_and_bundle_paths_derive_under_home(self) -> None:
        home = Path("/invented/home")
        paths = self.layout.paths(home)
        self.assertEqual(paths.app_dir, home / "Applications")
        self.assertEqual(
            paths.app_bundle, home / "Applications" / "Usage Window Primer.app"
        )
        self.assertEqual(
            paths.legacy_bundle, paths.data_dir / "Usage Window Primer.app"
        )
        self.assertEqual(paths.settings_file, paths.data_dir / "settings.json")
        self.assertEqual(
            uwp_layout.state_dir(self.layout, home), home / ".usage_window_primer"
        )

    def test_primer_label_with_slash_is_refused(self) -> None:
        bad = {
            **BASE_VALUES,
            "primer_label": "local/usage-window-primer",
            "state_dir": ".usage_window_primer",
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "layout.json"
            atomic_write.replace_text(path, json.dumps(bad))
            with self.assertRaises(mk_layout.LayoutError):
                uwp_layout.load_layout(path)

    def test_absolute_state_dir_is_refused(self) -> None:
        bad = {
            **BASE_VALUES,
            "primer_label": "local.usage-window-primer",
            "state_dir": "/tmp/outside",
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "layout.json"
            atomic_write.replace_text(path, json.dumps(bad))
            with self.assertRaises(mk_layout.LayoutError):
                uwp_layout.load_layout(path)


if __name__ == "__main__":
    unittest.main()
