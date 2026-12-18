"""`build`: the tray's bundle options, its app icon among them, handed to `menubar_kit`.

The build itself is the menu-bar kit's `mk_bundle`. This module supplies what is the
tray's own: the hardened runtime, the Info.plist key naming the app's icon
(`CFBundleIconFile`), and the resources step that supplies ``AppIcon.icns`` through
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
import uwp_icon

if TYPE_CHECKING:
    from app_host import Host
    from mk_layout import Layout

#: The app's icon drawings, committed beside the entry script by `uwp_icon`.
LARGE_ICON: Final = uwp_icon.ICON_DIR / uwp_icon.LARGE_NAME
SMALL_ICON: Final = uwp_icon.ICON_DIR / uwp_icon.SMALL_NAME


def icon_resources(
    host: Host, scratch: Path
) -> Mapping[str, Path]:  # pragma: only-on posix
    """The app's icon, built in the build's scratch folder from the committed drawings."""
    icns = app_icon.build_icns(LARGE_ICON, scratch, run=host.run, small_svg=SMALL_ICON)
    return {app_icon.ICNS_NAME: icns}


#: The menu-bar bundle with the hardened runtime and the app's icon.
OPTIONS: Final[mk_bundle.BundleOptions] = mk_bundle.BundleOptions(
    hardened_runtime=True,
    plist_extra=MappingProxyType({"CFBundleIconFile": app_icon.ICON_FILE_KEY}),
    resources=icon_resources,
)


def package_dir(host: Host) -> Path:
    """The Swift package folder: `app/` beside the entry script."""
    return host.script.parent / "app"


def run_build(
    host: Host, layout: Layout, package: Path, out_dir: Path, *, sign: bool
) -> int:  # pragma: only-on posix
    """Run `--mode build --out-dir DIR [--sign|--no-sign]` through `menubar_kit`."""
    return mk_bundle.run_build(
        host, layout, package, out_dir, sign=sign, options=OPTIONS
    )
