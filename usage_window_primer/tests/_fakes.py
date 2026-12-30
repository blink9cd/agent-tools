"""Test doubles shared by the grouped suites.

The stream builders produce ping output in the shape a real headless ping was measured
to emit, minus every request and session identifier.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import atomic_io as _atomic_io  # noqa: E402, F401 - puts atomic_write on sys.path
import atomic_write  # noqa: E402 - atomic_io's bootstrap put it on sys.path

RunResult = tuple[int, str, str]

# 2026-01-01T18:00:00Z, a fixed window end every suite can share.
RESET_EPOCH = 1767290400
RESET_AT = datetime(2026, 1, 1, 18, 0, tzinfo=UTC)

SYSTEM_INIT = json.dumps({"type": "system", "subtype": "init"})
SUCCESS_RESULT = json.dumps(
    {"type": "result", "subtype": "success", "is_error": False, "result": "ok"}
)
ERROR_RESULT = json.dumps(
    {"type": "result", "subtype": "error_during_execution", "is_error": True}
)
# The measured shape of an API error (an expired login among them): the subtype still reads
# "success" and only is_error marks the failure. The wording is illustrative, not captured.
CLI_ERROR_RESULT = json.dumps(
    {
        "type": "result",
        "subtype": "success",
        "is_error": True,
        "result": "OAuth session expired",
    }
)


def rate_limit_line(status: str, resets_at: object) -> str:
    """A rate_limit_event line whose five-hour window ends at *resets_at*."""
    return json.dumps(
        {
            "type": "rate_limit_event",
            "rate_limit_info": {
                "status": status,
                "resetsAt": resets_at,
                "rateLimitType": "five_hour",
                "unifiedWindows": {
                    "five_hour": {"utilization": 0.07, "resetsAt": resets_at},
                    "seven_day": {"utilization": 0.01, "resetsAt": 1767830400},
                },
            },
        }
    )


def stream(*lines: str) -> str:
    """Join event lines the way the CLI writes them: one JSON object per line."""
    return "\n".join(lines) + "\n"


def agy_usage_json(
    *,
    gemini_5h_rem: float | None = 1.0,
    gemini_5h_reset: str | None = "1970-01-01T00:00:00Z",
    gemini_weekly_rem: float | None = 0.85,
    gemini_weekly_reset: str | None = "2026-01-08T00:00:00Z",
    third_party_5h_rem: float | None = 1.0,
    third_party_5h_reset: str | None = "1970-01-01T00:00:00Z",
    third_party_weekly_rem: float | None = 0.90,
    third_party_weekly_reset: str | None = "2026-01-08T00:00:00Z",
    third_party_description: str | None = None,
) -> str:
    """An ``agy usage --json`` payload with configurable Gemini and 3P buckets."""
    payload = {
        "command": {
            "data": {
                "groups": [
                    {
                        "buckets": [
                            {
                                "id": "gemini-5h",
                                "remaining_fraction": gemini_5h_rem,
                                "reset_time": gemini_5h_reset,
                            },
                            {
                                "id": "gemini-weekly",
                                "remaining_fraction": gemini_weekly_rem,
                                "reset_time": gemini_weekly_reset,
                            },
                        ]
                    },
                    {
                        "name": "Claude and GPT models",
                        "description": third_party_description,
                        "buckets": [
                            {
                                "id": "3p-5h",
                                "remaining_fraction": third_party_5h_rem,
                                "reset_time": third_party_5h_reset,
                            },
                            {
                                "id": "3p-weekly",
                                "remaining_fraction": third_party_weekly_rem,
                                "reset_time": third_party_weekly_reset,
                            },
                        ],
                    },
                ]
            }
        }
    }
    return json.dumps(payload) + "\n"


@dataclass(frozen=True)
class Call:
    """One command a fake runner received."""

    argv: list[str]
    timeout: float
    env: Mapping[str, str] | None
    cwd: Path | None


@dataclass
class ScriptedRunner:
    """A `process_run.Runner` that answers from queues keyed on a command's first two words.

    The last answer in a queue repeats for every later call, so a steady state needs one
    entry. A Claude usage read shares ``-p`` with the ping, so its key is ``/usage``
    instead of the second word. A command with no queue raises KeyError, failing the
    test loudly instead of answering something plausible.
    """

    answers: dict[tuple[str, str], list[RunResult]]
    calls: list[Call] = field(default_factory=list)

    def __call__(
        self,
        argv: list[str],
        timeout: float,
        env: Mapping[str, str] | None,
        cwd: Path | None,
    ) -> RunResult:
        """Record the call and return the next scripted answer for its command."""
        self.calls.append(Call(list(argv), timeout, env, cwd))
        word = "/usage" if argv[1:3] == ["-p", "/usage"] else argv[1]
        queue = self.answers[(argv[0], word)]
        if len(queue) > 1:
            return queue.pop(0)
        return queue[0]

    def commands(self) -> list[list[str]]:
        """The argument vectors received, in order."""
        return [call.argv for call in self.calls]


def allow_notifications(state_dir: Path, *, allowed: bool = True) -> None:
    """Write `app-notifications.json` in *state_dir* so macOS handoff is allowed or skipped."""
    state_dir.mkdir(parents=True, exist_ok=True)
    atomic_write.replace_text(
        state_dir / "app-notifications.json",
        json.dumps({"allowed": allowed}) + "\n",
    )


def read_alert_notice(state_dir: Path) -> dict[str, str]:
    """Read and parse `alert-notice.json` from *state_dir*."""
    data = json.loads((state_dir / "alert-notice.json").read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return {str(k): str(v) for k, v in data.items()}
