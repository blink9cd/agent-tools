"""``failing_since``: when a target's current run of failed pings began.

The menu-bar tray acknowledges a failing target by it, so it must hold still while the run
lasts and be another moment for the next run.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT))
sys.path.insert(0, str(_TOOL_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import FAKE_CLAUDE, FIXED_NOW, install_config, make_seams, make_state  # noqa: E402 - import follows the sys.path bootstrap above
from ping_output import (  # noqa: E402 - same bootstrap
    OUTCOME_FAILED,
    OUTCOME_OK,
    OUTCOME_SIGNED_OUT,
    OUTCOME_TIMED_OUT,
    PingOutcome,
)
from state_store import (  # noqa: E402 - same bootstrap
    EMPTY_TARGET_STATE,
    TargetState,
    load_state,
    parse_state,
    save_state,
)
from usage_window_primer import main  # noqa: E402 - same bootstrap
from window_rules import apply_outcome, with_failing_since  # noqa: E402 - same bootstrap

_STEP = timedelta(minutes=5)


def _run(*kinds: str) -> list[TargetState]:
    """The state after each of *kinds*, five minutes apart, from an empty one."""
    states, state, now = [], EMPTY_TARGET_STATE, FIXED_NOW
    for kind in kinds:
        after = apply_outcome(state, PingOutcome(kind, None, ""), now)
        state = with_failing_since(state, after, now)
        states.append(state)
        now += _STEP
    return states


class FailingSinceTest(unittest.TestCase):
    """What starts a run of failures, keeps it, and ends it."""

    def test_a_run_keeps_its_start_through_every_failure_and_timeout(self) -> None:
        kinds = (OUTCOME_FAILED, OUTCOME_FAILED, OUTCOME_TIMED_OUT, OUTCOME_FAILED)
        since = [state.failing_since for state in _run(*kinds)]
        self.assertEqual(since, [FIXED_NOW] * 4)

    def test_the_next_run_has_another_start(self) -> None:
        for between in (OUTCOME_OK, OUTCOME_SIGNED_OUT):
            with self.subTest(between=between):
                states = _run(OUTCOME_FAILED, between, OUTCOME_FAILED)
                self.assertIsNone(states[1].failing_since)
                self.assertEqual(states[2].failing_since, FIXED_NOW + 2 * _STEP)

    def test_a_timeout_alone_is_no_failure(self) -> None:
        self.assertIsNone(_run(OUTCOME_TIMED_OUT)[0].failing_since)

    def test_a_run_recorded_before_the_field_existed_starts_now(self) -> None:
        old = replace(EMPTY_TARGET_STATE, last_outcome=OUTCOME_FAILED)
        after = with_failing_since(old, old, FIXED_NOW)
        self.assertEqual(after.failing_since, FIXED_NOW)

    def test_it_is_kept_in_the_file_and_absent_from_an_older_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            save_state(Path(tmp), make_state(claude=_run(OUTCOME_FAILED)[0]))
            loaded = load_state(Path(tmp)).targets["claude"]
        self.assertEqual(loaded.failing_since, FIXED_NOW)
        old = {"format": 2, "targets": {"claude": {"consecutive_failures": 1}}}
        self.assertIsNone(parse_state(old).targets["claude"].failing_since)

    def test_a_tick_records_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            install_config(state_dir)
            for now in (FIXED_NOW, FIXED_NOW + _STEP):
                answers = {(FAKE_CLAUDE, "-p"): [(1, "", "offline")]}
                seams = make_seams(Path(tmp) / "home", answers, now=now)[0]
                main(["--mode", "tick", "--state-dir", str(state_dir)], seams=seams)
            state = load_state(state_dir).targets["claude"]
        self.assertEqual(state.consecutive_failures, 2)
        self.assertEqual(state.failing_since, FIXED_NOW)


if __name__ == "__main__":
    unittest.main()
