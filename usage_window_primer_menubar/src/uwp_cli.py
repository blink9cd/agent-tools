"""Option pairing and mode dispatch for `menubar.py`.

Invalid option/mode combinations exit 2 with one `ERROR:` line; build, signing, launchd,
and filesystem failures exit 1. `switch`, `enable`, and `disable` print a single outcome
line on stdout for the Swift app to display and exit 0 (switched) or 2 (could not switch).

Entry point assumptions: imported by `menubar.py` after `uwp_libs.install` has placed the
shared libraries on `sys.path`.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Final, TextIO

import app_host
import launchd_agent
import mk_bundle
import mk_layout
import mk_status
import uwp_bundle
import uwp_icon
import uwp_install
import uwp_layout
import uwp_status
import uwp_switch

#: Exit code for a build, signing, launchd, or filesystem failure.
EXIT_FAILED: Final = 1
#: Exit code for a usage error, refusal, or switch failure.
EXIT_CANNOT: Final = 2
#: The modes that write or check the app icon's committed drawings; neither needs a host.
ICON_MODES: Final = ("icon-write", "icon-check")
#: The name the icon check's count line opens with.
ICON_TOOL: Final = "usage-window-primer icons"
_FAILURES: Final = (mk_bundle.BuildFailed, launchd_agent.LaunchdError, OSError)
_REFUSALS: Final = (mk_bundle.Refused, mk_layout.LayoutError)

#: Lazy host builder, invoked only by modes that touch the machine.
HostSource = Callable[[], app_host.Host]
#: Switch callback taking the resolved host and layout.
SwitchCall = Callable[[app_host.Host, mk_layout.Layout], int]


class UsageError(Exception):
    """An option given with a mode it does not belong to, or a missing required option."""


def check_pairing(args: argparse.Namespace) -> None:
    """Refuse options paired with the wrong mode or missing mode-required options."""
    portable_formula = getattr(args, "portable_formula", None)
    secure_timestamp = bool(getattr(args, "secure_timestamp", False))
    notarize_profile = getattr(args, "notarize_profile", None)
    signing_config = getattr(args, "signing_config", None)
    if args.mode == "build" and args.out_dir is None:
        raise UsageError("--mode build needs --out-dir")
    if args.mode != "build" and (
        args.out_dir is not None
        or args.sign is not None
        or portable_formula is not None
        or secure_timestamp
        or notarize_profile is not None
        or signing_config is not None
    ):
        raise UsageError(
            "--out-dir, --sign/--no-sign, --portable-formula, --secure-timestamp, "
            "--notarize-profile, and --signing-config are for --mode build only"
        )
    if args.mode == "build" and notarize_profile is not None:
        if args.sign is False or not secure_timestamp:
            raise UsageError(
                "--notarize-profile requires signing and --secure-timestamp"
            )
    if args.mode != "status" and args.format != "table":
        raise UsageError(f"--format {args.format} is for --mode status only")
    if args.mode == "switch" and args.state is None:
        raise UsageError("--mode switch needs --state")
    if args.mode != "switch" and args.state is not None:
        raise UsageError("--state is for --mode switch only")
    if args.mode != "switch" and args.label is not None:
        raise UsageError("--label is for --mode switch only")


def _status(host: app_host.Host, form: str) -> int:
    """Print the health report in `form` and return its exit code."""
    report = uwp_status.gather_status(host, uwp_layout.load_layout())
    if form == "json":
        print(mk_status.report_json(report), file=host.out)
    else:
        for line in mk_status.format_lines(report):
            print(line, file=host.out)
    return report.exit_code


def _switching(source: HostSource, call: SwitchCall, *, on: bool) -> int:
    """Run a switch call; a host or layout that cannot be built prints one line."""
    try:
        host = source()
        layout = uwp_layout.load_layout()
    except (ValueError, launchd_agent.LaunchdError, OSError) as error:
        return uwp_switch.report_unbuilt(on=on, error=error)
    return call(host, layout)


def _run_switch(args: argparse.Namespace, source: HostSource) -> int:
    """Dispatch `switch`, `enable`, and `disable`."""
    if args.mode == "switch":
        on = args.state == "on"
        label: str | None = args.label
        return _switching(
            source,
            lambda host, layout: uwp_switch.switch_primer(
                host, layout, on=on, label=label
            ),
            on=on,
        )
    on = args.mode == "enable"
    return _switching(
        source,
        lambda host, layout: uwp_switch.switch_own(host, layout, on=on),
        on=on,
    )


def _run_hosted(args: argparse.Namespace, host: app_host.Host, interpreter: str) -> int:
    """Dispatch `build`, `install`, `uninstall`, and `status`."""
    layout = uwp_layout.load_layout()
    if args.mode == "build":
        sign = True if args.sign is None else bool(args.sign)
        package = uwp_bundle.package_dir(host)
        return uwp_bundle.run_build(
            host,
            layout,
            package,
            args.out_dir,
            sign=sign,
            portable_formula=getattr(args, "portable_formula", None),
            secure_timestamp=bool(getattr(args, "secure_timestamp", False)),
            notarize_profile=getattr(args, "notarize_profile", None),
            signing_config=getattr(args, "signing_config", None),
        )
    if args.mode == "install":
        return uwp_install.install(host, layout, interpreter)
    if args.mode == "uninstall":
        uwp_install.uninstall(host, layout)
        return 0
    return _status(host, args.format)


def run_icons(write: bool, out: TextIO, folder: Path) -> int:
    """`icon-write` rewrites both drawings under `folder`; `icon-check` compares them.

    Check prints a STALE line for each drawing that is missing or differs from what
    `uwp_icon` draws now, then the count, and exits 1 when any is stale.
    """
    if write:
        for path in uwp_icon.write_all(folder):
            print(f"wrote {path.name}", file=out)
        return 0
    behind = uwp_icon.stale(folder)
    for path in behind:
        print(f"STALE: {path.name}", file=out)
    current = len(uwp_icon.drawings(folder)) - len(behind)
    print(f"{ICON_TOOL}: {current} current, {len(behind)} stale", file=out)
    if behind:
        print("Run --mode icon-write and commit both drawings.", file=out)
        return EXIT_FAILED
    return 0


def run_mode(
    args: argparse.Namespace, source: HostSource, *, interpreter: str, out: TextIO
) -> int:
    """Execute the parsed CLI mode, building the host only when needed."""
    if args.mode == "version":
        print(uwp_layout.load_layout().version, file=out)
        return 0
    if args.mode in ICON_MODES:
        # Looked up at call time, so a test can point it at a temporary folder.
        return run_icons(args.mode == "icon-write", out, uwp_icon.ICON_DIR)
    if args.mode in ("switch", "enable", "disable"):
        return _run_switch(args, source)
    return _run_hosted(args, source(), interpreter)


def _report(
    error: Exception,
    built: list[app_host.Host],
    given: app_host.Host | None,
    code: int,
) -> int:
    """Print `error` as one ERROR line on stderr and return `code`."""
    owner = built[0] if built else given
    print(f"ERROR: {error}", file=owner.err if owner is not None else sys.stderr)
    return code


def run_args(
    args: argparse.Namespace,
    *,
    host: app_host.Host | None,
    default_host: HostSource,
    interpreter: str,
    out: TextIO,
) -> int:
    """Validate `args`, run one mode, and return its exit code."""
    built: list[app_host.Host] = []

    def source() -> app_host.Host:
        built.append(host if host is not None else default_host())
        return built[-1]

    try:
        check_pairing(args)
        return run_mode(args, source, interpreter=interpreter, out=out)
    except (UsageError, *_REFUSALS) as error:
        return _report(error, built, host, EXIT_CANNOT)
    except _FAILURES as error:
        return _report(error, built, host, EXIT_FAILED)
