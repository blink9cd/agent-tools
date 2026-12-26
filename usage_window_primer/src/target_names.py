"""What each target is called wherever a person reads it.

The third-party Antigravity quota covers whichever models Antigravity lists today, so its
name comes from the last usage read; the built-in name stands in until one has been read.
The log and every option keep the target ID instead, which never changes.
"""

from __future__ import annotations

from state_store import (
    EMPTY_TARGET_STATE,
    TARGET_DISPLAY_NAMES,
    TARGET_IDS,
    PrimerState,
    TargetState,
)


def display_name(target_id: str, state: TargetState) -> str:
    """*target_id*'s name: the one its last usage read found, else the built-in one."""
    if state.usage is not None and state.usage.display_name is not None:
        return state.usage.display_name
    return TARGET_DISPLAY_NAMES.get(target_id, target_id)


def display_names(state: PrimerState) -> dict[str, str]:
    """Every target's `display_name`, keyed by target ID."""
    return {
        tid: display_name(tid, state.targets.get(tid, EMPTY_TARGET_STATE))
        for tid in TARGET_IDS
    }
