"""Shared fakes for the tray's suites: the kit's fake host over the tray's real layout.

Nothing here reaches a real agent, `launchctl`, git, swift, codesign, or the real home
folder: `make_kit` builds the menu-bar kit's fake host (`_mk_fixtures`, over signed_app's
fakes) on a temporary home, with an invented checkout holding this folder's entry script,
its `app/` package folder, and the sibling `usage_window_primer/usage_window_primer.py`; inkscape, sips, and
iconutil answer through signed_app's `IconTools` fake.

Entry point assumptions: imported by the suites in this folder; puts the tray's folder,
its `src/`, and the shared libraries on `sys.path` so any suite can also run alone.
"""

from __future__ import annotations

import dataclasses
import json
import os
import sys
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

_FOLDER = Path(__file__).resolve().parents[1]
if str(_FOLDER) not in sys.path:
    sys.path.insert(0, str(_FOLDER))
if str(_FOLDER / "src") not in sys.path:
    sys.path.insert(0, str(_FOLDER / "src"))

import uwp_libs  # noqa: E402 - after the path lines above

uwp_libs.install()

import mk_libs  # noqa: E402 - on sys.path once uwp_libs.install has run
import uwp_layout  # noqa: E402 - as above

_KIT_TESTS = str(
    mk_libs.library_dirs(Path(__file__).resolve(), ("menubar_kit",))[0] / "tests"
)
if _KIT_TESTS not in sys.path:
    sys.path.insert(0, _KIT_TESTS)

import _mk_fixtures as mkfx  # noqa: E402 - after the kit tests path insert
from _app_fixtures import IconTools  # noqa: E402 - on sys.path once _mk_fixtures is imported

#: The entry script's place in the invented checkout, as it sits in this tree.
SCRIPT = "usage_window_primer_menubar/menubar.py"
#: The primer script's place in the invented checkout, beside this tray.
PRIMER_SCRIPT = "usage_window_primer/usage_window_primer.py"
#: The invented interpreter's place beside the checkout; nothing ever runs it.
PYTHON = "venv/bin/python3"


@dataclass
class Kit(mkfx.Kit):
    """The kit's fake host over the tray's real layout, with an invented interpreter."""

    python: Path = Path()
    #: inkscape, sips and iconutil's fake, in front of the kit's other tools.
    icon_tools: IconTools | None = None

    @property
    def primer_script(self) -> Path:
        """The invented checkout's primer script, `usage_window_primer.py`."""
        return self.checkout / PRIMER_SCRIPT

    def settings_text(self) -> str:
        """The settings file's text."""
        return self.paths.settings_file.read_text(encoding="utf-8")

    def write_settings(self, document: object) -> None:
        """Write `document` as the settings file's JSON."""
        self.paths.settings_file.parent.mkdir(parents=True, exist_ok=True)
        self.paths.settings_file.write_text(
            json.dumps(document), encoding="utf-8", newline="\n"
        )

    def put_app(self) -> None:
        """An installed app, its agent loaded, and settings naming the primer script."""
        self.install_app()
        self.write_settings({"format": 1, "primer_script": str(self.primer_script)})

    def put_plist(self, label: str) -> None:
        """An installed plist for `label` in the fake LaunchAgents folder."""
        plist = self.paths.launch_agents_dir / f"{label}.plist"
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_bytes(b"invented plist")


def make_kit(test: unittest.TestCase) -> Kit:
    """A fake host on a temporary home with the tray's layout; removed with `test`.

    The Swift package folder sits beside the entry script, as `app/` does in this tree,
    and `usage_window_primer.py` in the sibling folder; nothing here runs swift,
    codesign, launchctl, or git for real.
    """
    layout = uwp_layout.load_layout()
    base = mkfx.make_host_kit(test, script=SCRIPT, product=layout.executable)
    shared = {
        field_.name: getattr(base, field_.name) for field_ in dataclasses.fields(base)
    }
    package = base.host.script.parent / "app"
    package.mkdir(parents=True)
    kit = Kit(
        **shared,
        layout=layout,
        paths=layout.paths(base.home),
        package=package,
        python=mkfx.touch(base.checkout.parent / PYTHON),
    )
    mkfx.touch(base.host.script)
    mkfx.touch(kit.primer_script)
    mkfx._answer_print_with_text(kit)  # noqa: SLF001 - the kit's own seam, shared on purpose
    # inkscape, sips and iconutil are answered here, so no test renders anything real;
    # INKSCAPE names an invented path, so the inkscape lookup never reads the real host.
    kit.icon_tools = IconTools(kit.host.run)
    kit.host = dataclasses.replace(
        kit.host, run=kit.icon_tools.run, uid=base.home.lstat().st_uid
    )
    patched = mock.patch.dict(os.environ, {"INKSCAPE": "/opt/example/inkscape"})
    patched.start()
    test.addCleanup(patched.stop)
    return kit
