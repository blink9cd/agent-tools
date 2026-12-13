"""Load and expose `usage_window_primer_menubar`'s `layout.json` contract.

Reads the kit's base keys plus `app_dir` and the tray's two declared extras:
`primer_label` (validated as a single path-part name) and `state_dir` (validated as a
home-relative path). Every path derived by the tray flows through `load_layout`.

Entry point assumptions: imported after `uwp_libs.install` has placed `menubar_kit` on
`sys.path`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

import mk_layout

#: The tray's folder, holding `layout.json`.
TRAY_DIR: Final = Path(__file__).resolve().parents[1]
#: The layout file every mode reads.
LAYOUT_FILE: Final = TRAY_DIR / "layout.json"
#: Declared extra holding the primer agent's launchd label.
PRIMER_LABEL_KEY: Final = "primer_label"
#: Declared extra holding the home-relative primer state directory.
STATE_DIR_KEY: Final = "state_dir"
#: Extras validated as single path-part names.
NAME_KEYS: Final = frozenset({PRIMER_LABEL_KEY})
#: Extras validated as home-relative paths.
PATH_KEYS: Final = frozenset({STATE_DIR_KEY})


def load_layout(path: Path = LAYOUT_FILE) -> mk_layout.Layout:
    """Read and validate the layout file at `path` with the tray's declared extras."""
    return mk_layout.load_layout(path, name_keys=NAME_KEYS, path_keys=PATH_KEYS)


def primer_label(layout: mk_layout.Layout) -> str:
    """Return the declared primer agent label from `layout`."""
    return layout.extras[PRIMER_LABEL_KEY]


def state_dir(layout: mk_layout.Layout, home: Path) -> Path:
    """Return the primer state directory resolved under `home`."""
    return home / layout.extras[STATE_DIR_KEY]
