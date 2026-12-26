"""Somewhere for output to go when the process has no console.

Under ``pythonw.exe``, which is how a Windows scheduled task runs without flashing a
console, ``sys.stdout`` and ``sys.stderr`` are None, so every ``ERROR:`` and ``WARNING:`` line a
tick writes would be lost. Each missing stream is replaced by an append-mode log file in
the state directory: ``task.out.log`` and ``task.err.log``, the twins of the
``launchd.out.log`` and ``launchd.err.log`` launchd captures on macOS. A stream that
exists is used as it is, so a run from a terminal or under launchd is unchanged.
"""

from __future__ import annotations

import os
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

from atomic_io import is_link_like

OUT_LOG_NAME = "task.out.log"
ERR_LOG_NAME = "task.err.log"
LOG_ENCODING = "utf-8"
# A log line must never be the thing that fails: an unencodable character (a lone
# surrogate from a filename) is escaped rather than raised.
LOG_ERRORS = "backslashreplace"
# LF on every host, as usage_window_primer.log is written: the bytes do not depend on the machine.
LOG_NEWLINE = "\n"
LOG_MAX_BYTES = 1024 * 1024
_LOG_FILE_MODE = 0o600
_DIR_MODE = 0o700


def _ensure_safe_dir(state_dir: Path) -> None:
    """Create *state_dir* if absent, refusing symbolic links, reparse points, and files."""
    try:
        info = state_dir.lstat()
    except FileNotFoundError:
        state_dir.mkdir(mode=_DIR_MODE, parents=True, exist_ok=True)
        info = state_dir.lstat()
    if is_link_like(info.st_mode, getattr(info, "st_file_attributes", 0)):
        raise OSError(f"{state_dir} is a symbolic link or reparse point")
    if not stat.S_ISDIR(info.st_mode):
        raise OSError(f"{state_dir} is not a directory")


def _precheck_and_rotate(path: Path) -> os.stat_result | None:
    """Verify *path* is a plain regular file if present, rotating when over `LOG_MAX_BYTES`."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if is_link_like(info.st_mode, getattr(info, "st_file_attributes", 0)):
        raise OSError(f"{path.name} is a symbolic link or reparse point")
    if not stat.S_ISREG(info.st_mode):
        raise OSError(f"{path.name} is not a regular file")
    if info.st_size >= LOG_MAX_BYTES:
        os.replace(path, path.with_name(f"{path.name}.1"))
        return None
    return info


def _stream_or_log(stream: TextIO | None, path: Path) -> TextIO:
    """*stream* when there is one; otherwise *path*, opened safely for appending."""
    if stream is not None:
        return stream
    _ensure_safe_dir(path.parent)
    before = _precheck_and_rotate(path)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    flags = (
        os.O_WRONLY
        | os.O_APPEND
        | nofollow
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_NOCTTY", 0)
    )
    if before is None:
        flags |= os.O_CREAT | os.O_EXCL
    descriptor = os.open(path, flags, _LOG_FILE_MODE)
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode):
            raise OSError(f"{path.name} is not a regular file")
        if before is not None:
            if not nofollow and not (before.st_ino and opened.st_ino):
                raise OSError(
                    f"{path.name} cannot be checked against a swap on this volume"
                )
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                raise OSError(f"{path.name} was replaced between check and open")
        if sys.platform == "win32":  # pragma: only-on win32
            pass
        else:  # pragma: only-on posix
            os.fchmod(descriptor, _LOG_FILE_MODE)
        return os.fdopen(
            descriptor,
            "a",
            encoding=LOG_ENCODING,
            errors=LOG_ERRORS,
            newline=LOG_NEWLINE,
        )
    except BaseException:
        os.close(descriptor)
        raise


def open_missing_streams(
    out: TextIO | None, err: TextIO | None, state_dir: Path
) -> tuple[TextIO, TextIO]:
    """Each None stream replaced by an append-mode UTF-8 file in *state_dir*.

    The caller owns any file opened here; `missing_streams_opened` closes them for it.
    """
    opened_out = _stream_or_log(out, state_dir / OUT_LOG_NAME)
    try:
        opened_err = _stream_or_log(err, state_dir / ERR_LOG_NAME)
    except BaseException:
        if opened_out is not out:
            opened_out.close()
        raise
    return opened_out, opened_err


@contextmanager
def missing_streams_opened(
    out: TextIO | None, err: TextIO | None, state_dir: Path
) -> Iterator[tuple[TextIO, TextIO]]:
    """`open_missing_streams`, closing on exit only the files it opened."""
    streams = open_missing_streams(out, err, state_dir)
    try:
        yield streams
    finally:
        for opened, given in zip(streams, (out, err), strict=True):
            if opened is not given:
                opened.close()
