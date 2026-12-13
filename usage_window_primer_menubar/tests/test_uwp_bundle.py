"""Tests for `uwp_bundle`: plain menu-bar bundle options with zero Inkscape dependency."""

from __future__ import annotations

import plistlib
import sys
import unittest

import _uwp_fixtures as fx
import mk_bundle
import uwp_bundle


class BundleTest(unittest.TestCase):
    """Verify `uwp_bundle` uses default kit options and builds without external icons."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.out_dir = self.kit.home / "built"

    def test_options_enable_hardened_runtime_with_no_external_resources(self) -> None:
        self.assertEqual(
            uwp_bundle.OPTIONS, mk_bundle.BundleOptions(hardened_runtime=True)
        )
        self.assertTrue(uwp_bundle.OPTIONS.hardened_runtime)
        self.assertIsNone(uwp_bundle.OPTIONS.resources)

    def test_info_plist_sets_ls_ui_element_and_no_icns_file(self) -> None:
        info = plistlib.loads(mk_bundle.info_plist(self.kit.layout, uwp_bundle.OPTIONS))
        self.assertTrue(info["LSUIElement"])
        self.assertNotIn("CFBundleIconFile", info)

    def test_package_dir_is_app_beside_entry_script(self) -> None:
        self.assertEqual(
            uwp_bundle.package_dir(self.kit.host),
            self.kit.host.script.parent / "app",
        )

    @unittest.skipIf(
        sys.platform == "win32", "building a macOS .app bundle needs POSIX"
    )
    def test_run_build_assembles_plain_bundle(self) -> None:
        package = uwp_bundle.package_dir(self.kit.host)
        code = uwp_bundle.run_build(
            self.kit.host, self.kit.layout, package, self.out_dir, sign=False
        )
        self.assertEqual(code, 0)
        bundle = self.out_dir / self.kit.layout.app_name
        self.assertTrue(mk_bundle.bundle_executable(bundle, self.kit.layout).is_file())
        self.assertFalse((bundle / "Contents" / "Resources" / "AppIcon.icns").exists())

    @unittest.skipIf(
        sys.platform == "win32", "building a macOS .app bundle needs POSIX"
    )
    def test_run_build_signs_when_requested(self) -> None:
        self.kit.write_identity()
        package = uwp_bundle.package_dir(self.kit.host)
        code = uwp_bundle.run_build(
            self.kit.host, self.kit.layout, package, self.out_dir, sign=True
        )
        self.assertEqual(code, 0)
        codesign_calls = [c for c in self.kit.tools.calls if c[0] == "codesign"]
        self.assertTrue(codesign_calls)


if __name__ == "__main__":
    unittest.main()
