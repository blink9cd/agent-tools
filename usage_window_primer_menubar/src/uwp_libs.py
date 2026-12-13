"""Put the shared libraries the tray's command imports on `sys.path`.

Importing this module does nothing; `install` does the work. The kit's own `mk_libs` does
the bounded search for each library, but it lives inside the menu-bar kit, so this module
first finds the kit's `src/` the same bounded way (a fixed number of this file's ancestors,
never up to the file system's root) and then hands the rest to `mk_libs`, counting from
this file so the bound is this file's own.

Entry point assumptions: imported by `menubar.py` and by the suites' path bootstrap, which
call `install` once before importing any shared library. A library not found is an
`ImportError`. A missing kit raises before anything is added, so `sys.path` is unchanged.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Final

#: Every shared library the tray's modules import, the kit last: it brings the layout
#: reader, the bundle, the agent, the status checks, and the switch.
LIBRARIES: Final = (
    "stdio_utf8",
    "help_formatter",
    "atomic_write",
    "launchd_agent",
    "signed_app",
    "menubar_kit",
)
#: The kit's folder name directly under the project root.
_KIT: Final = "menubar_kit"
#: This file sits at `<root>/usage_window_primer_menubar/src/`, so the root is parents[2],
#: the third ancestor; three is the exact bound with no margin.
_ANCESTORS: Final = 3


def _kit_src(start: Path) -> Path:
    """The kit's `src/` folder, found by the bounded upward search from `start`."""
    for base in list(start.parents)[:_ANCESTORS]:
        candidate = base / _KIT / "src"
        if (candidate / "mk_libs.py").is_file():
            return candidate
    raise ImportError(f"{start.name}: library {_KIT} not found")


def install(start: Path | None = None) -> None:
    """Put the kit's `src/` and every shared library in `LIBRARIES` on `sys.path`, once."""
    origin = Path(__file__).resolve() if start is None else start
    kit_src = _kit_src(origin)
    if str(kit_src) not in sys.path:
        sys.path.insert(0, str(kit_src))
    import mk_libs  # noqa: PLC0415 - importable only once the kit's src/ is on the path

    mk_libs.install(origin, LIBRARIES)
