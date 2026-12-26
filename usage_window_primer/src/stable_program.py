"""The paths the launchd agent stores, spelled so a Homebrew upgrade keeps them.

`launchd_agent.stable_path` holds the rule; this module only finds that shared library, in
the workspace's ``utilities/`` tree or beside this tool's folder in an export, and applies
it to the plain strings this tool's plist is built from.

Entry point assumptions: import-only.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Final

#: This file sits at ``<root>/projects/agent_tools/usage_window_primer/src/``, so the
#: root is its fifth ancestor, and an export's root its third.
_ANCESTORS: Final = 5

# Only the nearest match is taken, and it is appended, so this tool's own modules win.
sys.path += [
    str(folder)
    for ancestor in list(Path(__file__).resolve().parents)[:_ANCESTORS]
    for container in ("utilities", "")
    for folder in (ancestor / container / "launchd_agent",)
    if (folder / "launchd_agent.py").is_file()
][:1]

import launchd_agent  # noqa: E402 - import follows the sys.path bootstrap above


def stable_program(python: str, script: str) -> list[str]:
    """*python* and *script*, each through its formula's ``opt`` link when it has one."""
    return [str(launchd_agent.stable_path(Path(path))) for path in (python, script)]
