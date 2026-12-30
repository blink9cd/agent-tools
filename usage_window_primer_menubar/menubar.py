#!/usr/bin/env python3
"""menubar: the command line of `usage_window_primer`'s menu-bar tray.

The modes are ``version``, ``build``, ``install``, ``uninstall``, ``status``, ``enable``,
``disable``, ``switch``, ``icon-write``, and ``icon-check``; see ``menubar.md`` and
``src/uwp_*.py`` for details (``uwp_icon`` holds the app icon's drawings).

Importing this module puts ``src/`` and the shared libraries (through
`uwp_libs.install`) on ``sys.path``, so it runs from any working directory with no
install step.

Entry point assumptions: run as a script, or imported for `main` and `build_parser` by
the test suite.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

#: This tool's private modules.
SRC_DIR: Final = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(SRC_DIR))

import uwp_libs  # noqa: E402 - after the bootstrap above

uwp_libs.install()
import signed_app  # noqa: E402, F401 - puts signed_app's src/ and libraries on sys.path
import app_host  # noqa: E402 - on sys.path once uwp_libs.install has run
import help_formatter  # noqa: E402 - as above
import stdio_utf8  # noqa: E402 - as above
import uwp_cli  # noqa: E402 - as above

#: Supported CLI modes.
MODES: Final = (
    "version",
    "build",
    "install",
    "uninstall",
    "status",
    "enable",
    "disable",
    "switch",
    *uwp_cli.ICON_MODES,
)
#: Supported output formats for `--mode status`.
FORMATS: Final = ("table", "json")
#: Supported target states for `--mode switch`.
STATES: Final = ("on", "off")
#: This file, resolved: the entry script the host names and the settings record.
ENTRY_SCRIPT: Final = Path(__file__).resolve()
#: The interpreter `install` records in settings: as launched, never resolved.
INTERPRETER: Final = sys.executable
#: Epilog printed in `--help`, documenting prerequisites, run order, and exit codes.
EPILOG: Final = (
    "Prerequisites: Python >=3.12 (see pyproject.toml) and macOS 14 or later. "
    "build and install need the Swift toolchain; build --sign (the default) and install "
    "also need codesign (a signing identity in ~/.config/swift_gate/signing.toml, "
    "outside every checkout, is recommended and falls back to ad-hoc signing when "
    "absent, except with --signing-config, --secure-timestamp, or --notarize-profile). "
    "build and install copy the pre-rendered icon/AppIcon.icns "
    "by default; Inkscape (or INKSCAPE naming it), sips, and iconutil are only needed "
    "when icon/AppIcon.icns is absent or being regenerated. icon-write and icon-check "
    "need none of these. "
    "Run order: build (optional, to verify compilation), then install from the main "
    "checkout, never a linked worktree, with the interpreter the app's commands should "
    "run under; the checkout must hold usage_window_primer/usage_window_primer.py. "
    "switch toggles strictly local.usage-window-primer (refusing any other label). "
    "Exit codes: 0 done or, for status, healthy/off; 1 build, sign, launchd, or "
    "filesystem failure, or, for status, needs attention; 2 usage error or refused, "
    "or, for status, cannot judge (including not installed); for switch, enable, and "
    "disable, 0 switched and 2 could not; icon-write rewrites the app icon's two "
    "committed drawings, and icon-check exits 0 when both are current, 1 when any is "
    "stale; version always exits 0."
)


def real_host() -> app_host.Host:  # pragma: only-on posix
    """Build this process's host with `ENTRY_SCRIPT` and no fstab."""
    return app_host.real_host(ENTRY_SCRIPT, fstab=None)


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line parser; every argument is a named option."""
    parser = argparse.ArgumentParser(
        description=(
            "Build, install, check, and switch the Usage Window Primer menu-bar tray."
        ),
        epilog=EPILOG,
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    parser.add_argument("--mode", required=True, choices=MODES, help="what to do")
    parser.add_argument(
        "--format",
        choices=FORMATS,
        default="table",
        help="for --mode status: text lines or one JSON object",
    )
    parser.add_argument(
        "--state",
        choices=STATES,
        default=None,
        help="for --mode switch: required target state (on or off)",
    )
    parser.add_argument(
        "--label",
        default=None,
        help="for --mode switch: optional label; must match local.usage-window-primer",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        metavar="DIR",
        help="for --mode build: output directory for the assembled .app bundle",
    )
    parser.add_argument(
        "--sign",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=(
            "for --mode build: sign and verify the bundle (signed by default; pass "
            "--no-sign to skip)"
        ),
    )
    parser.add_argument(
        "--portable-formula",
        default=None,
        metavar="FORMULA",
        help=(
            "for --mode build: emit portable homebrew-runtime.json resolving FORMULA "
            "at runtime"
        ),
    )
    parser.add_argument(
        "--secure-timestamp",
        action="store_true",
        default=False,
        help="for --mode build: sign with a Developer ID secure timestamp (--timestamp)",
    )
    parser.add_argument(
        "--notarize-profile",
        default=None,
        metavar="PROFILE",
        help=(
            "for --mode build: notarize, staple, verify, and zip the signed bundle "
            "using Keychain profile PROFILE (requires signing and --secure-timestamp)"
        ),
    )
    parser.add_argument(
        "--signing-config",
        default=None,
        metavar="FILE",
        help=(
            "for --mode build: the signing setting naming this build's codesign "
            "identity, outside every checkout; unset means "
            "~/.config/swift_gate/signing.toml (needs a signed build)"
        ),
    )
    return parser


def main(
    argv: Sequence[str] | None = None, *, host: app_host.Host | None = None
) -> int:
    """Run one CLI mode and return its exit code; `host` replaces the real host."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser().parse_args(argv)
    return uwp_cli.run_args(
        args,
        host=host,
        default_host=real_host,
        interpreter=INTERPRETER,
        out=sys.stdout,
    )


if __name__ == "__main__":  # pragma: no cover - the CLI entry point; main() is tested
    sys.exit(main(sys.argv[1:]))
