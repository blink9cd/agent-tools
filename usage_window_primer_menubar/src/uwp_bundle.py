"""`build`: the tray's bundle options, its app icon among them, handed to `menubar_kit`.

The build itself is the menu-bar kit's `mk_bundle`. This module supplies what is the
tray's own: the hardened runtime, the Info.plist keys naming the app's icon
(`CFBundleIconFile`) and its `usage-window-primer://` URL scheme (`CFBundleURLTypes`) for
alert notification hand-off, and the resources step that supplies ``AppIcon.icns`` through
signed_app's `app_icon`. By default it copies the pre-rendered ``icon/AppIcon.icns``
beside the two committed SVG drawings (`uwp_icon` writes them, through
``--mode icon-write``; never edit them by hand); when ``AppIcon.icns`` is absent or
regenerated, `app_icon` renders the SVGs with Inkscape into the build's scratch folder,
the small drawing for 32 pixels and below. That icon is the app's only one; the Swift app
draws only its menu-bar glyph.

Entry point assumptions: imported after `uwp_libs.install` has placed `menubar_kit` and
`signed_app` on `sys.path`; importing `signed_app` first puts its `src/` there too.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

import signed_app  # noqa: F401 - puts signed_app's src/ and its libraries on sys.path

import app_icon
import mk_bundle
import sa_notarize
import uwp_icon

if TYPE_CHECKING:
    from app_host import Host
    from mk_layout import Layout

#: The app's icon drawings, committed beside the entry script by `uwp_icon`.
LARGE_ICON: Final = uwp_icon.ICON_DIR / uwp_icon.LARGE_NAME
SMALL_ICON: Final = uwp_icon.ICON_DIR / uwp_icon.SMALL_NAME
#: Homebrew prefix-relative Python interpreter path for portable Cask builds.
PORTABLE_PYTHON_REL: Final = "libexec/venv/bin/python"
#: Homebrew prefix-relative menubar entry script path for portable Cask builds.
PORTABLE_SCRIPT_REL: Final = "libexec/usage_window_primer_menubar/menubar.py"
#: Homebrew prefix-relative primer script path for portable Cask builds.
PORTABLE_PRIMER_SCRIPT_REL: Final = "libexec/usage_window_primer/usage_window_primer.py"


def icon_resources(
    host: Host, scratch: Path
) -> Mapping[str, Path]:  # pragma: only-on posix
    """The app's icon, built in the build's scratch folder from the committed drawings."""
    icns = app_icon.build_icns(LARGE_ICON, scratch, run=host.run, small_svg=SMALL_ICON)
    return {app_icon.ICNS_NAME: icns}


#: The custom URL scheme the app registers for primer alert notification hand-off.
URL_SCHEME: Final = "usage-window-primer"
#: The URL type identifier registered in Info.plist.
URL_TYPE_NAME: Final = "local.usage-window-primer.menubar"
#: The menu-bar bundle with the hardened runtime, the app's icon, and its URL scheme.
OPTIONS: Final[mk_bundle.BundleOptions] = mk_bundle.BundleOptions(
    hardened_runtime=True,
    plist_extra=MappingProxyType(
        {
            "CFBundleIconFile": app_icon.ICON_FILE_KEY,
            "CFBundleURLTypes": [
                {
                    "CFBundleURLName": URL_TYPE_NAME,
                    "CFBundleURLSchemes": [URL_SCHEME],
                }
            ],
        }
    ),
    resources=icon_resources,
)


def bundle_options(
    *,
    portable_formula: str | None = None,
    secure_timestamp: bool = False,
) -> mk_bundle.BundleOptions:
    """Return `BundleOptions` for local or portable notarizable builds."""
    if portable_formula is None and not secure_timestamp:
        return OPTIONS
    runtime = (
        None
        if portable_formula is None
        else {
            "formula": portable_formula,
            "python_rel": PORTABLE_PYTHON_REL,
            "script_rel": PORTABLE_SCRIPT_REL,
            "scripts": {"primer": PORTABLE_PRIMER_SCRIPT_REL},
        }
    )
    return mk_bundle.BundleOptions(
        hardened_runtime=True,
        plist_extra=OPTIONS.plist_extra,
        resources=icon_resources,
        secure_timestamp=secure_timestamp,
        homebrew_runtime=runtime,
    )


def package_dir(host: Host) -> Path:
    """The Swift package folder: `app/` beside the entry script."""
    return host.script.parent / "app"


def run_build(
    host: Host,
    layout: Layout,
    package: Path,
    out_dir: Path,
    *,
    sign: bool,
    portable_formula: str | None = None,
    secure_timestamp: bool = False,
    notarize_profile: str | None = None,
    signing_config: str | None = None,
) -> int:  # pragma: only-on posix
    """Run `--mode build --out-dir DIR [--sign|--no-sign]` through `menubar_kit`."""
    if notarize_profile is not None:
        if not sign or not secure_timestamp:
            raise mk_bundle.Refused(
                "--notarize-profile requires signing and --secure-timestamp"
            )
        mk_bundle.validate_notarize_profile(notarize_profile)
    options = bundle_options(
        portable_formula=portable_formula, secure_timestamp=secure_timestamp
    )
    code = mk_bundle.run_build(
        host,
        layout,
        package,
        out_dir,
        sign=sign,
        options=options,
        signing_config=signing_config,
    )
    if notarize_profile is not None:
        bundle = out_dir / layout.app_name
        result = sa_notarize.notarize_bundle(
            host,
            bundle,
            keychain_profile=notarize_profile,
            out_zip=out_dir / f"{layout.app_name}.zip",
        )
        print(
            f"notarized {result.zip_path} (sha256 {result.sha256})",
            file=host.out,
        )
    return code
