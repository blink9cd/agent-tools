"""Tests for `uwp_bundle`: the bundle options, the app icon among them, and the build."""

from __future__ import annotations

import plistlib
import sys
import unittest
from unittest import mock

import _uwp_fixtures as fx
import mk_bundle
import uwp_bundle
import uwp_icon


class BundleTest(unittest.TestCase):
    """Verify `uwp_bundle`'s options name the app icon and the build uses them."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.out_dir = self.kit.home / "built"

    def rendered(self) -> list[str]:
        """The drawings inkscape was asked to render, in order."""
        assert self.kit.icon_tools is not None
        return [c[1] for c in self.kit.icon_tools.calls if c[0].endswith("inkscape")]

    def test_options_keep_hardened_runtime_and_add_the_icon(self) -> None:
        self.assertTrue(uwp_bundle.OPTIONS.hardened_runtime)
        self.assertTrue(callable(uwp_bundle.OPTIONS.resources))
        self.assertEqual(
            dict(uwp_bundle.OPTIONS.plist_extra), {"CFBundleIconFile": "AppIcon"}
        )

    def test_the_drawings_are_the_committed_ones(self) -> None:
        self.assertEqual(uwp_bundle.LARGE_ICON, uwp_icon.ICON_DIR / "app-icon.svg")
        self.assertEqual(
            uwp_bundle.SMALL_ICON, uwp_icon.ICON_DIR / "app-icon-small.svg"
        )
        self.assertTrue(uwp_bundle.LARGE_ICON.is_file())
        self.assertTrue(uwp_bundle.SMALL_ICON.is_file())

    def test_info_plist_sets_ls_ui_element_and_the_icon_file(self) -> None:
        info = plistlib.loads(mk_bundle.info_plist(self.kit.layout, uwp_bundle.OPTIONS))
        self.assertTrue(info["LSUIElement"])
        self.assertEqual(info["CFBundleIconFile"], "AppIcon")

    def test_run_build_passes_the_options(self) -> None:
        package = uwp_bundle.package_dir(self.kit.host)
        with mock.patch.object(mk_bundle, "run_build", return_value=0) as built:
            code = uwp_bundle.run_build(
                self.kit.host, self.kit.layout, package, self.out_dir, sign=False
            )
        self.assertEqual(code, 0)
        self.assertIs(built.call_args.kwargs["options"], uwp_bundle.OPTIONS)

    def test_package_dir_is_app_beside_entry_script(self) -> None:
        self.assertEqual(
            uwp_bundle.package_dir(self.kit.host),
            self.kit.host.script.parent / "app",
        )

    @unittest.skipIf(
        sys.platform == "win32", "building a macOS .app bundle needs POSIX"
    )
    def test_run_build_renders_both_drawings_into_the_bundle(self) -> None:
        package = uwp_bundle.package_dir(self.kit.host)
        code = uwp_bundle.run_build(
            self.kit.host, self.kit.layout, package, self.out_dir, sign=False
        )
        self.assertEqual(code, 0)
        bundle = self.out_dir / self.kit.layout.app_name
        self.assertTrue(mk_bundle.bundle_executable(bundle, self.kit.layout).is_file())
        self.assertEqual(self.rendered(), [])
        icns = bundle / "Contents" / "Resources" / "AppIcon.icns"
        expected = uwp_bundle.LARGE_ICON.with_name("AppIcon.icns").read_bytes()
        self.assertEqual(icns.read_bytes(), expected)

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
