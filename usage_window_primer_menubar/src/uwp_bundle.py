"""`build`: the tray's plain menu-bar bundle options handed to `menubar_kit`.

Enables the macOS hardened runtime with zero Inkscape or external icon-rendering
dependency; the app draws its menu-bar and Dock icons natively in Swift.

Entry point assumptions: imported after `uwp_libs.install` has placed `menubar_kit` and
`signed_app` on `sys.path`.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Final

import mk_bundle

if TYPE_CHECKING:
    from app_host import Host
    from mk_layout import Layout

#: Plain menu-bar bundle options with hardened runtime and no external icon pipeline.
OPTIONS: Final[mk_bundle.BundleOptions] = mk_bundle.BundleOptions(hardened_runtime=True)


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
