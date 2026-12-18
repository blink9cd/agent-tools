"""The Toolkit Launcher's client, reached only by location.

Private to the usage window primer (its `src/` folder); the `uwp_` prefix keeps the name
from shadowing another tool's module in a shared process.

Why this exists
---------------
Started through the team-signed launcher, the tick agent's program carries the same Team
ID as the tray app its plist names in `AssociatedBundleIdentifiers`, which is what lets
macOS Login Items list the agent under that app; and launchd keys the agent's launch
constraint on the launcher's signing identity rather than the interpreter's cdhash, which
the next interpreter upgrade changes. Everything that runs once a launcher is found lives
in the launcher client (`_CLIENT_DIR` / `_CLIENT_MODULE`) in the upstream repository; this
module only finds that client,
so a tree without the launcher (the published export among them, which lays the tool out
under other folder names) installs the direct form exactly as before.

The client is looked for under one root only, with no search upward: the folder as many
levels above this module as `_LAYOUT` has parts, taken only when this module sits at
exactly that path under it and it holds `.git`. It is never imported by a static `import`
statement, so this project's import closure does not need the launcher's folder.

Entry point assumptions: import-only, standard library only.
"""

from __future__ import annotations

import importlib
import importlib.machinery
import sys
from pathlib import Path
from types import ModuleType
from typing import Final

#: The client's module name, and its folder relative to the checkout root.
_CLIENT_MODULE: Final = "launcher_client"
_CLIENT_DIR: Final = ("utilities", "stable_launcher", "src")
#: What marks a checkout's root: a folder in a primary checkout, a file in a linked worktree.
_CHECKOUT_MARKER: Final = ".git"
#: This module's path relative to the upstream checkout root: the only layout a root is taken from.
_LAYOUT: Final = (
    "projects",
    "agent_tools",
    "usage_window_primer",
    "src",
    "uwp_launcher.py",
)
#: Where this module sits. Read at call time, so a test can point it into another tree.
_LOCATION = Path(__file__).resolve()


def launcher_root(location: Path) -> Path | None:
    """The upstream checkout root holding `location`, or None: never a search upward."""
    depth = len(_LAYOUT)
    if len(location.parts) <= depth or location.parts[-depth:] != _LAYOUT:
        return None
    root = location.parents[depth - 1]
    return root if (root / _CHECKOUT_MARKER).exists() else None


def load_client() -> ModuleType | None:
    """`launcher_client` from this module's checkout root, imported; None when absent.

    Looked up in its own folder alone first, so a same-named module elsewhere on
    `sys.path` is never taken for it.
    """
    root = launcher_root(_LOCATION)
    if root is None:
        return None
    folder = str(root.joinpath(*_CLIENT_DIR))
    if importlib.machinery.PathFinder.find_spec(_CLIENT_MODULE, [folder]) is None:
        return None
    if folder not in sys.path:
        sys.path.insert(0, folder)
    return importlib.import_module(_CLIENT_MODULE)
