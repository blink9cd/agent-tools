"""Install and verify the ``remote-session-reviver`` scheduled task ``SKILL.md``.

Eliminates manual creation of hidden ``~/.claude/scheduled-tasks/remote-session-reviver``
folders and manual copying of ``SKILL.md``. Runs dry-run by default; pass ``--apply`` with
``--mode install-skill`` to create the directory and atomically install or update
``SKILL.md`` with symlink and path guards.
"""

from __future__ import annotations

import argparse
import stat
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

# stdio_utf8, help_formatter, and atomic_write, at one fixed place each: their folders
# directly under the repository root, this file's grandparent.
sys.path += [
    str(Path(__file__).resolve().parents[1] / name)
    for name in ("stdio_utf8", "help_formatter", "atomic_write")
]

import atomic_write
import help_formatter
import stdio_utf8

SKILL_FILENAME = "SKILL.md"
TASK_RELATIVE_PARTS = (".claude", "scheduled-tasks", "remote-session-reviver")
MODES = ("install-skill", "check-skill")
EXIT_OK = 0
EXIT_DIFF = 1
EXIT_USAGE = 2
_DIR_MODE = 0o700
_FILE_MODE = 0o600
_SKILL_MAX_BYTES = 1024 * 1024
_UNSAFE_CATEGORIES = frozenset({"Cc", "Cs"})


@dataclass(frozen=True)
class Seams:
    """Host seams injectable for tests without touching the real home directory."""

    home: Path = field(default_factory=Path.home)
    out: TextIO = field(default_factory=lambda: sys.stdout)
    err: TextIO = field(default_factory=lambda: sys.stderr)


def default_target_dir(home: Path) -> Path:
    """The default Claude scheduled-task folder under *home*."""
    return home.joinpath(*TASK_RELATIVE_PARTS)


def default_source_path() -> Path:
    """The sibling ``SKILL.md`` beside this script, derived at runtime."""
    return Path(__file__).resolve().parent / SKILL_FILENAME


def _has_control_char(text: str) -> bool:
    """Whether *text* holds a Unicode control character (Cc) or lone surrogate (Cs)."""
    return any(unicodedata.category(ch) in _UNSAFE_CATEGORIES for ch in text)


def _check_path_text(option: str, path: Path) -> str | None:
    """Return an error reason when *path* contains an unsafe control character."""
    if _has_control_char(str(path)):
        return f"{option} must not contain a control character"
    return None


def _read_source(source: Path) -> tuple[bytes | None, str | None]:
    """Read *source* as bytes via nofollow, refusing links, non-files, and oversized files."""
    try:
        return (
            atomic_write.read_bytes_nofollow(source, max_bytes=_SKILL_MAX_BYTES).data,
            None,
        )
    except atomic_write.ReadRefused as exc:
        return None, f"source {source} refused: {exc}"
    except OSError as exc:
        return None, f"source {SKILL_FILENAME} cannot be read: {exc}"


def _relative_walk_root(target_dir: Path, home: Path) -> tuple[Path, tuple[str, ...]]:
    """Choose the trusted base directory and relative components to inspect for symlinks."""
    resolved_home = home.resolve()
    for candidate in (resolved_home, home):
        try:
            return resolved_home, target_dir.relative_to(candidate).parts
        except ValueError:
            continue
    for system_alias in (Path("/tmp"), Path("/var")):
        try:
            rel_alias = target_dir.relative_to(system_alias).parts
        except ValueError:
            continue
        return system_alias.resolve(), rel_alias
    if target_dir.is_absolute():
        return Path(target_dir.anchor), target_dir.parts[1:]
    return Path("."), target_dir.parts


def _check_target_ancestors(target_dir: Path, home: Path) -> str | None:
    """Verify no existing component down to *target_dir* is a symlink or non-directory."""
    current, rel_parts = _relative_walk_root(target_dir, home)
    for part in rel_parts:
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            break
        except OSError as exc:
            return f"cannot inspect target path {current}: {exc}"
        if atomic_write.is_link_like(
            info.st_mode, getattr(info, "st_file_attributes", 0)
        ):
            return f"refusing symlink or reparse point in target path: {current}"
        if not stat.S_ISDIR(info.st_mode):
            return f"target path component is not a directory: {current}"
    return None


def _read_destination(dest: Path) -> tuple[bytes | None, str | None]:
    """Read *dest* if present via nofollow, refusing links, non-files, and oversized files."""
    try:
        return (
            atomic_write.read_bytes_nofollow(dest, max_bytes=_SKILL_MAX_BYTES).data,
            None,
        )
    except FileNotFoundError:
        return None, None
    except atomic_write.ReadRefused as exc:
        return None, f"destination {dest} refused: {exc}"
    except OSError as exc:
        return None, f"cannot read destination {dest}: {exc}"


def build_parser(default_dir: Path, default_source: Path) -> argparse.ArgumentParser:
    """Build the named-option CLI parser with live defaults and prerequisites."""
    parser = argparse.ArgumentParser(
        description=(
            "Install or verify the remote-session-reviver SKILL.md inside Claude's "
            "scheduled-tasks directory without manual hidden-folder dragging."
        ),
        formatter_class=help_formatter.UnsetHidingFormatter,
        epilog=(
            "Prerequisites: Python 3.12 or newer.\n\n"
            "Run order: --mode install-skill (dry-run preview), then "
            "--mode install-skill --apply to create the folder and install SKILL.md "
            "atomically; --mode check-skill any time to verify the installed copy.\n\n"
            "Exit codes: 0 success or up to date; 1 installed SKILL.md is missing or "
            "out of date (--mode check-skill); 2 bad arguments, symlink refusal, or "
            "unreadable source/destination."
        ),
    )
    parser.add_argument("--mode", required=True, choices=MODES, help="What to do.")
    parser.add_argument(
        "--apply",
        action="store_true",
        default=False,
        help="install-skill only: create the folder and write SKILL.md; omit for a dry-run preview.",
    )
    parser.add_argument(
        "--target-dir",
        type=Path,
        default=default_dir,
        help="Scheduled-task directory that receives SKILL.md.",
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=default_source,
        help="Source SKILL.md file to install or compare against.",
    )
    return parser


def _run_install_skill(
    source_bytes: bytes, target_dir: Path, *, apply: bool, seams: Seams
) -> int:
    """Handle ``--mode install-skill`` (dry-run by default; atomic install with ``--apply``)."""
    dest = target_dir / SKILL_FILENAME
    existing, dest_err = _read_destination(dest)
    if dest_err is not None:
        print(f"ERROR: {dest_err}", file=seams.err)
        return EXIT_USAGE
    if existing == source_bytes:
        print(f"Up to date: {dest}", file=seams.out)
        return EXIT_OK
    action = "update" if existing is not None else "install"
    if not apply:
        if not target_dir.exists():
            print(f"DRY-RUN: would create directory {target_dir}", file=seams.out)
        print(
            f"DRY-RUN: would {action} {dest} ({len(source_bytes)} bytes); "
            "re-run with --apply to write",
            file=seams.out,
        )
        return EXIT_OK
    try:
        target_dir.mkdir(parents=True, exist_ok=True, mode=_DIR_MODE)
        atomic_write.replace_bytes(dest, source_bytes, mode=_FILE_MODE)
    except OSError as exc:
        print(f"ERROR: could not install {dest}: {exc}", file=seams.err)
        return EXIT_USAGE
    verb = "Updated" if existing is not None else "Installed"
    print(f"{verb} {dest}", file=seams.out)
    return EXIT_OK


def _run_check_skill(source_bytes: bytes, target_dir: Path, *, seams: Seams) -> int:
    """Handle ``--mode check-skill``: compare installed ``SKILL.md`` against source."""
    dest = target_dir / SKILL_FILENAME
    existing, dest_err = _read_destination(dest)
    if dest_err is not None:
        print(f"ERROR: {dest_err}", file=seams.err)
        return EXIT_USAGE
    if existing is None:
        print(f"Missing: {dest}", file=seams.out)
        return EXIT_DIFF
    if existing != source_bytes:
        print(f"Out of date: {dest}", file=seams.out)
        return EXIT_DIFF
    print(f"Up to date: {dest}", file=seams.out)
    return EXIT_OK


def main(argv: list[str] | None = None, *, seams: Seams | None = None) -> int:
    """Parse arguments and run ``install-skill`` or ``check-skill``."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    active = seams if seams is not None else Seams()
    parser = build_parser(default_target_dir(active.home), default_source_path())
    args = parser.parse_args(argv)
    if args.mode == "check-skill" and args.apply:
        print("ERROR: --apply is for --mode install-skill only", file=active.err)
        return EXIT_USAGE
    for option, path in (("--target-dir", args.target_dir), ("--source", args.source)):
        text_err = _check_path_text(option, path)
        if text_err is not None:
            print(f"ERROR: {text_err}", file=active.err)
            return EXIT_USAGE
    source = args.source.expanduser()
    target_dir = args.target_dir.expanduser()
    source_bytes, src_err = _read_source(source)
    if src_err is not None or source_bytes is None:
        print(f"ERROR: {src_err}", file=active.err)
        return EXIT_USAGE
    ancestor_err = _check_target_ancestors(target_dir, active.home)
    if ancestor_err is not None:
        print(f"ERROR: {ancestor_err}", file=active.err)
        return EXIT_USAGE
    if args.mode == "install-skill":
        return _run_install_skill(
            source_bytes, target_dir, apply=args.apply, seams=active
        )
    return _run_check_skill(source_bytes, target_dir, seams=active)


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
