"""Antigravity usage probe and priming ping runner tests."""

from __future__ import annotations

import json
import sys
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _fakes import ScriptedRunner  # noqa: E402 - import follows the sys.path bootstrap above
from agy_output import AGY_GEMINI_TARGET  # noqa: E402 - same bootstrap
from agy_runner import (  # noqa: E402 - same bootstrap
    AGY_PING_TIMEOUT_SECONDS,
    AGY_PRINT_TIMEOUT_ARG,
    AGY_USAGE_TIMEOUT_SECONDS,
    build_agy_ping_command,
    build_agy_usage_command,
    run_agy_ping,
    run_agy_usage,
)
from ping_output import OUTCOME_LIMITED, OUTCOME_OK  # noqa: E402 - same bootstrap

_AGY = "/opt/fake/bin/agy"
_STATE_DIR = Path("/opt/fake/state")
_NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
_RESET = _NOW + timedelta(hours=4, minutes=30)


class AgyCommandTest(unittest.TestCase):
    """Exact argument vectors for Antigravity usage and priming calls."""

    def test_usage_command_argv(self) -> None:
        self.assertEqual(build_agy_usage_command(_AGY), [_AGY, "usage", "--json"])

    def test_ping_command_argv(self) -> None:
        self.assertEqual(
            build_agy_ping_command(
                _AGY,
                model="gemini-4-hydrogen-low",
                prompt="Reply with the single word: ok",
            ),
            [
                _AGY,
                # ``agy --print`` consumes the immediately following argument as its prompt.
                "--print",
                "Reply with the single word: ok",
                "--model",
                "gemini-4-hydrogen-low",
                "--disable-slash-commands",
                "--output-format",
                "json",
                "--print-timeout",
                AGY_PRINT_TIMEOUT_ARG,
            ],
        )
        # The CLI's own limit is past the runner's, so the runner's is the one that fires
        # and a slow ping is known as slow.
        self.assertEqual(AGY_PRINT_TIMEOUT_ARG, "150s")
        self.assertGreater(
            float(AGY_PRINT_TIMEOUT_ARG.removesuffix("s")), AGY_PING_TIMEOUT_SECONDS
        )


class AgyRunnerTest(unittest.TestCase):
    """Invoking Antigravity commands through an injected Runner."""

    def test_run_agy_usage_passes_exact_argv_timeout_and_cwd(self) -> None:
        payload = json.dumps(
            {
                "command": {
                    "data": {
                        "groups": [
                            {
                                "buckets": [
                                    {
                                        "id": "gemini-5h",
                                        "remaining_fraction": 0.95,
                                        "reset_time": _RESET.isoformat(),
                                    }
                                ]
                            }
                        ]
                    }
                }
            }
        )
        runner = ScriptedRunner({(_AGY, "usage"): [(0, payload, "")]})
        snapshot = run_agy_usage(runner, _AGY, cwd=_STATE_DIR, now=_NOW)
        (call,) = runner.calls
        self.assertEqual(call.argv, [_AGY, "usage", "--json"])
        self.assertEqual(call.timeout, 120.0)
        self.assertEqual(call.timeout, AGY_USAGE_TIMEOUT_SECONDS)
        self.assertIsNone(call.env)
        self.assertEqual(call.cwd, _STATE_DIR)
        self.assertEqual(snapshot.outcome, "ok")
        self.assertEqual(
            snapshot.buckets[AGY_GEMINI_TARGET].five_hour_resets_at, _RESET
        )

    def test_run_agy_ping_passes_exact_argv_timeout_and_cwd(self) -> None:
        runner = ScriptedRunner({(_AGY, "--print"): [(0, '{"result": "ok"}', "")]})
        outcome = run_agy_ping(
            runner,
            _AGY,
            model="claude-sonnet-5-5-low",
            prompt="Reply with the single word: ok",
            cwd=_STATE_DIR,
        )
        (call,) = runner.calls
        self.assertEqual(
            call.argv,
            [
                _AGY,
                "--print",
                "Reply with the single word: ok",
                "--model",
                "claude-sonnet-5-5-low",
                "--disable-slash-commands",
                "--output-format",
                "json",
                "--print-timeout",
                "150s",
            ],
        )
        self.assertEqual(call.timeout, 120.0)
        self.assertEqual(call.timeout, AGY_PING_TIMEOUT_SECONDS)
        self.assertIsNone(call.env)
        self.assertEqual(call.cwd, _STATE_DIR)
        self.assertEqual(outcome.kind, OUTCOME_OK)

    def test_run_agy_ping_classifies_limited_failure(self) -> None:
        runner = ScriptedRunner({(_AGY, "--print"): [(1, "", "quota exceeded")]})
        outcome = run_agy_ping(
            runner,
            _AGY,
            model="gemini-4-hydrogen-low",
            prompt="ok",
            cwd=_STATE_DIR,
        )
        self.assertEqual(outcome.kind, OUTCOME_LIMITED)


if __name__ == "__main__":
    unittest.main()
