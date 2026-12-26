"""Build and run Antigravity CLI usage probes and priming pings.

Both commands run with ``cwd`` set to the private primer state directory so no
workspace repository rules or files are loaded into the priming session.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Final

from agy_output import AgyUsageSnapshot, parse_agy_ping_output, parse_agy_usage_json
from ping_output import PingOutcome
from process_run import Runner

# Zero-token usage probe timeout.
AGY_USAGE_TIMEOUT_SECONDS: Final = 120.0
# Inner CLI print timeout passed to ``agy --print``. It is past the outer one, so a slow ping
# ends at the outer limit and is recorded as a timeout. Were it the shorter, the CLI would
# give up first with an error of its own, and slow would read as failed.
AGY_PRINT_TIMEOUT_ARG: Final = "150s"
# Outer ``bounded_run`` timeout wrapping ``agy --print``.
AGY_PING_TIMEOUT_SECONDS: Final = 120.0


def build_agy_usage_command(agy_path: str) -> list[str]:
    """The argument vector for one zero-cost ``agy usage --json`` probe."""
    return [agy_path, "usage", "--json"]


def build_agy_ping_command(agy_path: str, *, model: str, prompt: str) -> list[str]:
    """The argument vector for one lean headless ``agy --print`` priming ping."""
    return [
        agy_path,
        # ``agy --print`` takes the prompt as its option value, not as a trailing positional arg.
        "--print",
        prompt,
        "--model",
        model,
        "--disable-slash-commands",
        "--output-format",
        "json",
        "--print-timeout",
        AGY_PRINT_TIMEOUT_ARG,
    ]


def run_agy_usage(
    runner: Runner, agy_path: str, *, cwd: Path, now: datetime
) -> AgyUsageSnapshot:
    """Run ``agy usage --json`` from *cwd* and parse the returned quota snapshot."""
    argv = build_agy_usage_command(agy_path)
    code, stdout, stderr = runner(argv, AGY_USAGE_TIMEOUT_SECONDS, None, cwd)
    return parse_agy_usage_json(stdout, stderr, code, now=now)


def run_agy_ping(
    runner: Runner, agy_path: str, *, model: str, prompt: str, cwd: Path
) -> PingOutcome:
    """Send one headless ``agy --print`` priming ping from *cwd* and classify it."""
    argv = build_agy_ping_command(agy_path, model=model, prompt=prompt)
    code, stdout, stderr = runner(argv, AGY_PING_TIMEOUT_SECONDS, None, cwd)
    return parse_agy_ping_output(stdout, stderr, code)
