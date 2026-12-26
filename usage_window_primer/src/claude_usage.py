"""Read how much of the Claude subscription is left, without sending a message.

``claude -p /usage`` answers from the account's own usage report: no model is called
(``num_turns`` is 0), so it spends nothing and opens no window. Its stream-json output
carries the limits on an ``assistant`` event, beside ``message``, as
``usage_report.rate_limits.limits``.

This interface is OBSERVED, on CLI 2.1.326, and not documented anywhere: a CLI update may
change or drop it without notice. So every field is untrusted, an unknown or malformed
limit is skipped, and nothing about priming depends on the answer. A plan that reports no
5-hour limit says nothing about whether a window is open.

A signed-out CLI still exits 0 with a success result; only the limits are missing. A read
that finds none therefore asks ``claude auth status`` which of the two it was. One killed at
its limit asks nothing more: the CLI was too slow to answer once already.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import datetime
from pathlib import Path
from typing import Final

from agy_output import parse_reset_time
from ping_output import dict_at, json_objects
from ping_runner import build_ping_env, probe_auth_status
from process_run import TIMEOUT_EXIT_CODE, Runner
from usage_record import (
    KIND_FIVE_HOUR,
    KIND_WEEKLY,
    KIND_WEEKLY_SCOPED,
    LABEL_FIVE_HOUR,
    LABEL_WEEKLY,
    STATUS_FAILED,
    STATUS_OK,
    STATUS_SIGNED_OUT,
    STATUS_TIMED_OUT,
    UsageLimit,
    bounded_label,
)

# Measured at 4 to 8 s on a quiet machine; the limit is for a loaded one.
CLAUDE_USAGE_TIMEOUT_SECONDS: Final = 120.0
_FULL_PERCENT: Final = 100
_WEEKLY_ALL: Final = "weekly_all"
# The 5-hour limit's own name was never observed, so either spelling is accepted.
_FIVE_HOUR_NAMES: Final = ("session", "five_hour")


def build_usage_command(claude_path: str) -> list[str]:
    """The argument vector for one usage read, isolated the way the ping is."""
    return [
        claude_path,
        "-p",
        "/usage",
        "--setting-sources",
        "",
        "--tools",
        "",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--max-turns",
        "1",
        "--output-format",
        "stream-json",
        "--verbose",
    ]


def _raw_limits(text: str) -> Iterator[dict[str, object]]:
    """Every limit object reported by an assistant event in *text*."""
    for event in json_objects(text):
        if event.get("type") != "assistant":
            continue
        report = dict_at(event, "usage_report")
        limits = dict_at(report, "rate_limits").get("limits")
        if isinstance(limits, list):
            yield from (entry for entry in limits if isinstance(entry, dict))


def _remaining(percent: object) -> float | None:
    """The fraction left when *percent* is used, or None when it is no percentage."""
    # bool is an int subclass: JSON true must not read as one percent.
    if isinstance(percent, bool) or not isinstance(percent, int | float):
        return None
    # NaN fails every comparison, so it is refused here too.
    if not percent >= 0:
        return None
    return (_FULL_PERCENT - min(percent, _FULL_PERCENT)) / _FULL_PERCENT


def _kind_and_label(entry: dict[str, object]) -> tuple[str, str] | None:
    """Which limit *entry* is and what to call it, or None when it is not a known one."""
    kind = entry.get("kind")
    scope = dict_at(entry, "scope")
    # A limit on one surface is not the account's own, and has no label here.
    if scope.get("surface") is not None:
        return None
    name = dict_at(scope, "model").get("display_name")
    model = bounded_label(name) if isinstance(name, str) else ""
    if kind == _WEEKLY_ALL:
        return KIND_WEEKLY, LABEL_WEEKLY
    if kind == KIND_WEEKLY_SCOPED:
        if not model:
            return None
        return KIND_WEEKLY_SCOPED, bounded_label(f"{LABEL_WEEKLY} {model}")
    named_five_hour = kind in _FIVE_HOUR_NAMES or entry.get("group") in _FIVE_HOUR_NAMES
    # One scoped to a model is not the account's window, and has no label of its own.
    if named_five_hour and not model:
        return KIND_FIVE_HOUR, LABEL_FIVE_HOUR
    return None


# fuzz-target
def parse_claude_usage(text: str, *, now: datetime) -> tuple[UsageLimit, ...]:
    """The limits one usage read's stream-json *text* reports, the first of each label.

    Never raises, whatever *text* holds. A reset that has passed or that no real limit
    could have is dropped without dropping its limit.
    """
    found: dict[str, UsageLimit] = {}
    for entry in _raw_limits(text):
        known = _kind_and_label(entry)
        remaining = _remaining(entry.get("percent"))
        if known is None or remaining is None:
            continue
        kind, label = known
        resets_at = parse_reset_time(
            entry.get("resets_at"), now=now, validate_five_hour=kind == KIND_FIVE_HOUR
        )
        found.setdefault(label, UsageLimit(kind, label, remaining, resets_at))
    return tuple(found.values())


def read_claude_usage(
    claude_path: str,
    state_dir: Path,
    *,
    now: datetime,
    runner: Runner,
    base_env: Mapping[str, str],
) -> tuple[str, tuple[UsageLimit, ...]]:
    """Read the usage from *state_dir*; return its status and the limits it found."""
    code, stdout, _stderr = runner(
        build_usage_command(claude_path),
        CLAUDE_USAGE_TIMEOUT_SECONDS,
        build_ping_env(base_env),
        state_dir,
    )
    if code == TIMEOUT_EXIT_CODE:
        return STATUS_TIMED_OUT, ()
    limits = parse_claude_usage(stdout, now=now) if code == 0 else ()
    if limits:
        return STATUS_OK, limits
    probe = probe_auth_status(claude_path, state_dir, runner=runner, base_env=base_env)
    if probe.logged_in is False:
        return STATUS_SIGNED_OUT, ()
    return (STATUS_TIMED_OUT if probe.timed_out else STATUS_FAILED), ()
