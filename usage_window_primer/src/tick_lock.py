"""One tick at a time per state directory.

A tick reads the whole of `state.json` when it starts and writes the whole of it back when
it ends, minutes later on a busy machine. The scheduler never starts a second copy of a
running job, but the tray's Ping Now starts a tick of its own. Two at once would both send
the same ping, and the one that finished last would write its older copy over what the
other had recorded, so the next tick would ping yet again.

The second tick therefore does nothing, and says so: the running one may be working on other
targets. The lock is the operating system's own and ends with its holder, however that dies, so the file can
stay in place and is never stale.
"""

from __future__ import annotations

import contextlib
import os
import stat
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Final, TextIO

from atomic_io import is_link_like

if sys.platform == "win32":  # pragma: only-on win32
    import msvcrt
else:  # pragma: only-on posix
    import fcntl

LOCK_FILENAME: Final = "tick.lock"
_PRIVATE_FILE_MODE: Final = 0o600
_EXIT_USAGE: Final = 2

if sys.platform == "win32":  # pragma: only-on win32

    def _try_lock(descriptor: int) -> bool:
        """Lock the open file without waiting; whether it was free."""
        try:
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        except PermissionError:
            return False
        return True

else:  # pragma: only-on posix

    def _try_lock(descriptor: int) -> bool:
        """Lock the open file without waiting; whether it was free."""
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True


def _check_state_dir(state_dir: Path) -> bool:
    """Whether *state_dir* is an existing real directory; raises OSError on links."""
    try:
        info = state_dir.lstat()
    except FileNotFoundError:
        return False
    if is_link_like(info.st_mode, getattr(info, "st_file_attributes", 0)):
        raise OSError(f"{state_dir} is a symbolic link or reparse point")
    return stat.S_ISDIR(info.st_mode)


def _precheck_lock(lock_path: Path) -> os.stat_result | None:
    """`lstat` of *lock_path* when present, refusing links and non-regular files."""
    try:
        info = lock_path.lstat()
    except FileNotFoundError:
        return None
    if is_link_like(info.st_mode, getattr(info, "st_file_attributes", 0)):
        raise OSError(f"{LOCK_FILENAME} is a symbolic link or reparse point")
    if not stat.S_ISREG(info.st_mode):
        raise OSError(f"{LOCK_FILENAME} is not a regular file")
    return info


def _open_lock(lock_path: Path) -> int:
    """Open *lock_path* without following links, verify identity, and tighten mode."""
    before = _precheck_lock(lock_path)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    flags = (
        os.O_RDWR | nofollow | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0)
    )
    if before is None:
        flags |= os.O_CREAT | os.O_EXCL
    # Python opens it non-inheritable, so a CLI this tick starts cannot keep it held.
    descriptor = os.open(lock_path, flags, _PRIVATE_FILE_MODE)
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise OSError(f"{LOCK_FILENAME} is not a regular file")
        if before is not None:
            if not nofollow and not (before.st_ino and opened.st_ino):
                raise OSError(
                    f"{LOCK_FILENAME} cannot be checked against a swap on this volume"
                )
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                raise OSError(f"{LOCK_FILENAME} was replaced between check and open")
        if sys.platform == "win32":  # pragma: only-on win32
            pass
        else:  # pragma: only-on posix
            os.fchmod(descriptor, _PRIVATE_FILE_MODE)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


@contextlib.contextmanager
def tick_lock(state_dir: Path) -> Iterator[bool]:
    """Hold *state_dir*'s tick lock for the block; yields whether it was free.

    A directory that does not exist has no state to guard, so nothing is created there and
    the tick is left to say what is missing. Raises OSError when the lock cannot be opened.
    """
    if not _check_state_dir(state_dir):
        yield True
        return
    descriptor = _open_lock(state_dir / LOCK_FILENAME)
    try:
        yield _try_lock(descriptor)
    finally:
        os.close(descriptor)


def run_exclusively(
    state_dir: Path,
    tick: Callable[[], int],
    skipped: Callable[[], int],
    *,
    out: TextIO,
    err: TextIO,
) -> int:
    """*tick*'s exit code, or *skipped*'s when another tick holds *state_dir*'s lock.

    *tick* must read its state and the time itself, so both are taken under the lock.
    """
    with contextlib.ExitStack() as held:
        try:
            free = held.enter_context(tick_lock(state_dir))
        except OSError as exc:
            print(f"ERROR: cannot lock {LOCK_FILENAME}: {exc}", file=err)
            return _EXIT_USAGE
        if free:
            return tick()
    print("Another tick is still running, so this one did nothing.", file=out)
    return skipped()
