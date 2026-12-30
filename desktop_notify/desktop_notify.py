#!/usr/bin/env python3
"""Show one desktop notification on macOS or Windows, the text never spliced into code.

Why this exists
---------------
Four tools each carried their own copy of a macOS notifier: the same three-line
`osascript` script with the title and body passed as argv items. This module is that
notifier written once, with a Windows backend beside it, so each tool hands it a title
and a body and reads back one `NotifyResult`.

How each platform shows it
--------------------------
On darwin it runs `/usr/bin/osascript` with an `on run argv` script and `--` then the
title and body as argv items, so a quote, a backslash or a leading dash in the text
cannot change what runs. On win32 it runs Windows PowerShell 5.1 (which still projects
the WinRT toast API) from `%SYSTEMROOT%` with `-EncodedCommand` and the constant
`TOAST_SCRIPT`; the title, body and app ID travel only as environment variables, and the
script puts the text into the toast with `CreateTextNode`, so the XML DOM escapes any
markup in it. The child's environment always holds a local SYSTEMROOT (the caller's,
else the fallback), since Windows PowerShell started without one dies at startup. Every
other platform answers `UNSUPPORTED` without running anything.

The process runner is a seam: tests pass a fake, so a test run never shows a
notification, and `real_run` (`bounded_run.run_bounded`, with no console window) is the
one real seam.

Entry point assumptions: imported as a library by sibling tools through a `sys.path`
bootstrap, or run as a CLI under Python 3.11+ to print each platform's argv
(`--print-argv`) or to show one notification by hand.
"""

from __future__ import annotations

import argparse
import base64
import enum
import json
import os
import subprocess
import sys
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PureWindowsPath
from typing import Final

# The sibling libraries, resolved from this file's location.
_HERE = Path(__file__).resolve().parent
sys.path.append(str(_HERE))
for _library in ("bounded_run", "help_formatter", "stdio_utf8"):
    sys.path.append(str(_HERE.parent / _library))

import help_formatter  # noqa: E402 - import follows the sys.path bootstrap above
import stdio_utf8  # noqa: E402 - import follows the sys.path bootstrap above
from bounded_run import run_bounded  # noqa: E402 - import follows the sys.path bootstrap above


class NotifyResult(enum.Enum):
    """What became of one notification."""

    SHOWN = "shown"
    FAILED = "failed"
    UNSUPPORTED = "unsupported"
    SKIPPED = "skipped"


#: Runs one argv under a timeout in seconds, in an environment, and returns its exit code.
RunCmd = Callable[[Sequence[str], float, Mapping[str, str]], int]

#: The bound on one notifier process; PowerShell's cold start is the slow case.
NOTIFY_TIMEOUT_S: Final = 15.0
#: The most characters a title and a body hold; a banner or toast cuts them short anyway.
TITLE_LIMIT: Final = 64
BODY_LIMIT: Final = 240
ELLIPSIS: Final = "\N{HORIZONTAL ELLIPSIS}"
#: Unicode categories shown escaped: controls, format characters, lone surrogates and
#: line or paragraph separators. A NUL or a lone surrogate would stop the process from
#: starting at all, and the rest can hide or reflow text.
_HIDDEN_CATEGORIES: Final = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})

DARWIN: Final = "darwin"
WIN32: Final = "win32"

OSASCRIPT: Final = "/usr/bin/osascript"
END_OF_OPTIONS: Final = "--"
_APPLESCRIPT: Final = (
    "on run argv",
    # prose: ignore[item-tag] AppleScript's own list syntax, not a cross-reference
    "display notification (item 2 of argv) with title (item 1 of argv)",
    "end run",
)

# Windows sets SYSTEMROOT in every process; the fallback is its default install
# location, for a stripped environment or a value that is not a local drive path. The
# same root names powershell.exe and is put in the child's environment.
SYSTEM_ROOT_VARIABLE: Final = "SYSTEMROOT"
SYSTEM_ROOT_FALLBACK: Final = "C:\\Windows"
_POWERSHELL_PARTS: Final = ("System32", "WindowsPowerShell", "v1.0", "powershell.exe")
_DRIVE_LENGTH: Final = 2

TITLE_VARIABLE: Final = "DESKTOP_NOTIFY_TITLE"
BODY_VARIABLE: Final = "DESKTOP_NOTIFY_BODY"
APP_ID_VARIABLE: Final = "DESKTOP_NOTIFY_APP_ID"
#: The AppUserModelID Windows registers for Windows PowerShell itself (the System32
#: known-folder GUID, then the path under it). An unpackaged script has no ID of its own,
#: and a toast under an unregistered ID is dropped silently, so toasts borrow this one
#: and read "Windows PowerShell" unless the caller passes a registered `app_id`.
DEFAULT_APP_ID: Final = (
    "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe"
)
#: Maximum length of a Windows AppUserModelID, per Microsoft's AUMID specification.
MAX_APP_ID_LENGTH: Final = 128

#: The toast script, constant so it can never carry the text. `CreateTextNode` lets the
#: XML DOM escape markup; any error exits 1 so the caller reads FAILED.
TOAST_SCRIPT: Final = """\
$ErrorActionPreference = 'Stop'
try {
    $manager = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
    [void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
    $xml = $manager::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
    $texts = $xml.GetElementsByTagName('text')
    [void]$texts.Item(0).AppendChild($xml.CreateTextNode([string]$env:DESKTOP_NOTIFY_TITLE))
    [void]$texts.Item(1).AppendChild($xml.CreateTextNode([string]$env:DESKTOP_NOTIFY_BODY))
    $toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
    $manager::CreateToastNotifier($env:DESKTOP_NOTIFY_APP_ID).Show($toast)
} catch {
    exit 1
}
exit 0
"""

_EXIT_OK: Final = 0
_EXIT_NOT_SHOWN: Final = 1
_DARWIN_ENV_ALLOWLIST: Final = frozenset(
    {"HOME", "LANG", "LC_ALL", "LC_CTYPE", "PATH", "TERM", "TMPDIR", "USER"}
)
_WIN32_ENV_ALLOWLIST: Final = frozenset(
    {
        "APPDATA",
        "COMSPEC",
        "LOCALAPPDATA",
        "NUMBER_OF_PROCESSORS",
        "OS",
        "PATHEXT",
        "PROCESSOR_ARCHITECTURE",
        "SYSTEMDRIVE",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "WINDIR",
    }
)


# fuzz-target
def safe_text(text: str, limit: int) -> str:
    """`text` with hidden characters escaped, cut to `limit` ending in an ellipsis.

    Raises `ValueError` for a `limit` below one, which could hold not even the ellipsis.
    """
    if limit < 1:
        raise ValueError(f"limit must be at least 1, got {limit}")
    parts: list[str] = []
    total = 0
    for char in text:
        piece = (
            char.encode("unicode_escape").decode("ascii")
            if unicodedata.category(char) in _HIDDEN_CATEGORIES
            else char
        )
        parts.append(piece)
        total += len(piece)
        if total > limit:
            return "".join(parts)[: limit - len(ELLIPSIS)] + ELLIPSIS
    return "".join(parts)


def validate_app_id(app_id: str) -> str:
    """Return `app_id` when it is a valid AppUserModelID, else raise `ValueError`.

    Rejects empty strings, values longer than `MAX_APP_ID_LENGTH`, leading or trailing
    whitespace, and any hidden or control character in `_HIDDEN_CATEGORIES`.
    """
    if not app_id or app_id != app_id.strip():
        raise ValueError(
            "app_id must be non-empty without leading or trailing whitespace"
        )
    if len(app_id) > MAX_APP_ID_LENGTH:
        raise ValueError(
            f"app_id length must be at most {MAX_APP_ID_LENGTH}, got {len(app_id)}"
        )
    if any(unicodedata.category(char) in _HIDDEN_CATEGORIES for char in app_id):
        raise ValueError("app_id must not contain control or hidden characters")
    return app_id


def powershell_path(environ: Mapping[str, str]) -> str:
    r"""``%SYSTEMROOT%\System32\WindowsPowerShell\v1.0\powershell.exe``; non-local roots fall back."""
    return str(system_root(environ).joinpath(*_POWERSHELL_PARTS))


def _root_keys(environ: Mapping[str, str]) -> list[str]:
    """Each key in `environ` naming SYSTEMROOT, in any case, as Windows matches names."""
    return [key for key in environ if key.upper() == SYSTEM_ROOT_VARIABLE]


def _local_root(environ: Mapping[str, str]) -> PureWindowsPath | None:
    """The caller's SYSTEMROOT when it is a clean absolute local drive path, else None."""
    keys = _root_keys(environ)
    raw = environ[keys[0]] if keys else ""
    if not raw or any(unicodedata.category(ch) in _HIDDEN_CATEGORIES for ch in raw):
        return None
    root = PureWindowsPath(raw)
    # A drive of exactly two characters is `X:`; a UNC share's drive is longer, and a
    # relative or drive-less path has none, so this keeps only local drive paths.
    if (
        root.is_absolute()
        and len(root.drive) == _DRIVE_LENGTH
        and ".." not in root.parts
    ):
        return root
    return None


def system_root(environ: Mapping[str, str]) -> PureWindowsPath:
    """The Windows folder: the caller's SYSTEMROOT when local, else `SYSTEM_ROOT_FALLBACK`."""
    return _local_root(environ) or PureWindowsPath(SYSTEM_ROOT_FALLBACK)


def allowlisted_darwin_env(environ: Mapping[str, str]) -> dict[str, str]:
    """Minimal allowlisted macOS child environment."""
    return {k: v for k, v in environ.items() if k in _DARWIN_ENV_ALLOWLIST}


def _allowlisted_win32_env(environ: Mapping[str, str]) -> dict[str, str]:
    """Minimal allowlisted Windows child environment, deduplicated case-insensitively."""
    kept: dict[str, str] = {}
    seen: set[str] = set()
    for key, value in environ.items():
        upper = key.upper()
        if upper in _WIN32_ENV_ALLOWLIST and upper not in seen:
            seen.add(upper)
            kept[key] = value
    return kept


def _with_system_root(env: dict[str, str]) -> dict[str, str]:
    """`env` holding a usable SYSTEMROOT: a local caller value kept, else the fallback.

    Windows PowerShell started without SystemRoot dies before running anything, and a
    caller's allowlisted child environment may well leave it out.
    """
    if _local_root(env) is not None:
        return env
    kept = {key: value for key, value in env.items() if key not in _root_keys(env)}
    return kept | {SYSTEM_ROOT_VARIABLE: SYSTEM_ROOT_FALLBACK}


def _encoded_toast_script() -> str:
    """`TOAST_SCRIPT` as `-EncodedCommand` takes it: base64 of its UTF-16LE bytes."""
    return base64.b64encode(TOAST_SCRIPT.encode("utf-16-le")).decode("ascii")


def _darwin_argv(title: str, body: str) -> list[str]:
    """The osascript argv, the text as argv items after `--`."""
    argv = [OSASCRIPT]
    for line in _APPLESCRIPT:
        argv += ["-e", line]
    return [*argv, END_OF_OPTIONS, title, body]


def notify_argv(
    title: str,
    body: str,
    *,
    platform: str,
    environ: Mapping[str, str],
    app_id: str | None = None,
) -> tuple[list[str], dict[str, str]] | None:
    """The argv and minimal allowlisted environment that show `(title, body)` on `platform`, else None.

    Both texts pass through `safe_text` first, and a non-None `app_id` is validated on
    every platform so caller typos fail everywhere. On win32 the allowlisted environment
    also carries the title, body and app ID (defaulting to `DEFAULT_APP_ID`), and a local
    SYSTEMROOT.
    """
    resolved_app_id = DEFAULT_APP_ID if app_id is None else validate_app_id(app_id)
    title = safe_text(title, TITLE_LIMIT)
    body = safe_text(body, BODY_LIMIT)
    if platform == DARWIN:
        return _darwin_argv(title, body), allowlisted_darwin_env(environ)
    if platform == WIN32:
        env = _with_system_root(_allowlisted_win32_env(environ)) | {
            TITLE_VARIABLE: title,
            BODY_VARIABLE: body,
            APP_ID_VARIABLE: resolved_app_id,
        }
        argv = [
            powershell_path(environ),
            "-NoProfile",
            "-NonInteractive",
            "-EncodedCommand",
            _encoded_toast_script(),
        ]
        return argv, env
    return None


def notify(
    title: str,
    body: str,
    *,
    platform: str,
    run: RunCmd,
    environ: Mapping[str, str],
    timeout_s: float = NOTIFY_TIMEOUT_S,
    app_id: str | None = None,
) -> NotifyResult:
    """Show `(title, body)` through `run`; a failure is a `FAILED` answer, never raised."""
    built = notify_argv(title, body, platform=platform, environ=environ, app_id=app_id)
    if built is None:
        return NotifyResult.UNSUPPORTED
    argv, env = built
    try:
        code = run(argv, timeout_s, env)
    except (OSError, subprocess.TimeoutExpired):
        return NotifyResult.FAILED
    return NotifyResult.SHOWN if code == _EXIT_OK else NotifyResult.FAILED


def real_run(
    argv: Sequence[str], timeout: float, env: Mapping[str, str]
) -> int:  # pragma: no cover - real host seam, replaced in every test
    """Run `argv` in `env` with a tree-killing timeout and no console window; its exit code."""
    return run_bounded(argv, timeout=timeout, env=env, hide_window=True).returncode


def _cli_app_id(value: str) -> str:
    """Validate `--app-id` for argparse, turning `ValueError` into a usage error."""
    try:
        return validate_app_id(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def build_parser() -> argparse.ArgumentParser:
    """The CLI's parser: every argument a named option."""
    parser = stdio_utf8.EscapingArgumentParser(
        description="Show one desktop notification, or print the argv that would show it.",
        formatter_class=help_formatter.ReqAwareDefaultsFormatter,
        epilog=(
            "Prerequisites: macOS with /usr/bin/osascript, or Windows with Windows "
            "PowerShell 5.1. Other platforms exit 1 as unsupported. Exit codes: 0 shown "
            "or printed, 1 failed or unsupported, 2 usage error."
        ),
    )
    parser.add_argument("--title", required=True, help="the notification's title")
    parser.add_argument("--body", required=True, help="the notification's body")
    parser.add_argument(
        "--platform",
        default=sys.platform,
        help="the platform to build for, as sys.platform names it",
    )
    parser.add_argument(
        "--app-id",
        default=None,
        type=_cli_app_id,
        help=(
            "Windows AppUserModelID for toast attribution; "
            "uses DEFAULT_APP_ID when omitted"
        ),
    )
    parser.add_argument(
        "--print-argv",
        action="store_true",
        help="print the argv and the variables it adds as JSON, running nothing",
    )
    return parser


def _print_argv(args: argparse.Namespace, environ: Mapping[str, str]) -> int:
    """Print the argv and the environment variables it adds; 1 when unsupported."""
    built = notify_argv(
        args.title,
        args.body,
        platform=args.platform,
        environ=environ,
        app_id=args.app_id,
    )
    if built is None:
        print(
            f"unsupported platform: {safe_text(args.platform, TITLE_LIMIT)}",
            file=sys.stderr,
        )
        return _EXIT_NOT_SHOWN
    argv, env = built
    added = {key: value for key, value in env.items() if environ.get(key) != value}
    print(json.dumps({"argv": argv, "env": added}, indent=2, ensure_ascii=False))
    return _EXIT_OK


def main(
    argv: Sequence[str] | None = None,
    *,
    run: RunCmd = real_run,
    environ: Mapping[str, str] = os.environ,
) -> int:
    """Run the CLI: print the argv with `--print-argv`, else show the notification."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser().parse_args(argv)
    if args.print_argv:
        return _print_argv(args, environ)
    result = notify(
        args.title,
        args.body,
        platform=args.platform,
        run=run,
        environ=environ,
        app_id=args.app_id,
    )
    print(result.value)
    return _EXIT_OK if result is NotifyResult.SHOWN else _EXIT_NOT_SHOWN


# Re-exported after core definitions so `app_handoff` can share them without a cycle.
from app_handoff import (  # noqa: E402 - intentional late re-export to avoid cycle
    alert_url as alert_url,
    app_notifications_allowed as app_notifications_allowed,
    handoff as handoff,
    notify_app as notify_app,
)

if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
