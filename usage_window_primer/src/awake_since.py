"""When this machine last woke or started, for a reader that runs before the first tick has.

macOS keeps both moments in the kernel. They are read through libc rather than by running
``sysctl``, which on a busy machine could itself be slow to answer. Elsewhere the moment is
not known, and a slow answer from before the machine slept reads as old until the next tick.
"""

from __future__ import annotations

import ctypes
import sys
from datetime import UTC, datetime
from typing import Final

_BOOT_TIME: Final = "kern.boottime"
# Zero until the first sleep since the machine started.
_WAKE_TIME: Final = "kern.waketime"


class _TimeVal(ctypes.Structure):
    """The C ``struct timeval`` both values are."""

    _fields_ = [("tv_sec", ctypes.c_long), ("tv_usec", ctypes.c_int32)]


def _kernel_seconds(name: str) -> int:  # pragma: only-on darwin
    """The kernel time *name* in whole seconds since the epoch; 0 when there is none."""
    value = _TimeVal()
    size = ctypes.c_size_t(ctypes.sizeof(value))
    libc = ctypes.CDLL(None)
    sysctl = libc.sysctlbyname
    sysctl.argtypes = [
        ctypes.c_char_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]
    sysctl.restype = ctypes.c_int
    failed = sysctl(
        name.encode("ascii"), ctypes.byref(value), ctypes.byref(size), None, 0
    )
    return 0 if failed else int(value.tv_sec)


def awake_since(platform: str = sys.platform) -> datetime | None:
    """The later of this machine's last wake and last start; None when not known."""
    if platform != "darwin":
        return None
    return _latest(_BOOT_TIME, _WAKE_TIME)


def _latest(*names: str) -> datetime | None:  # pragma: only-on darwin
    """The latest of the kernel times *names*, or None when there is none."""
    seconds = max(_kernel_seconds(name) for name in names)
    return datetime.fromtimestamp(seconds, UTC) if seconds else None
