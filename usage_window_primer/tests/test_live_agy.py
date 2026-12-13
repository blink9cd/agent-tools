"""Opt-in live read-only smoke test through the real ``agy usage --json`` CLI.

Every other suite fakes the runner, which proves classification but not the live CLI
JSON contract. Opt in with ``USAGE_WINDOW_PRIMER_LIVE_AGY=1``; skipped, not failed,
without that variable or without ``agy`` on PATH.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT / "src"))

from agy_output import AGY_3P_TARGET, AGY_GEMINI_TARGET  # noqa: E402 - import follows the sys.path bootstrap above
from agy_runner import run_agy_usage  # noqa: E402 - same bootstrap
from process_run import run_process  # noqa: E402 - same bootstrap

LIVE = os.environ.get("USAGE_WINDOW_PRIMER_LIVE_AGY") == "1"
AGY = shutil.which("agy")


@unittest.skipUnless(
    LIVE and AGY, "set USAGE_WINDOW_PRIMER_LIVE_AGY=1 with agy on PATH"
)
class LiveAgyUsageTest(unittest.TestCase):
    """A real ``agy usage --json`` read parses cleanly into Antigravity buckets."""

    def test_real_agy_usage_parses_known_buckets(self) -> None:
        assert AGY is not None
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = run_agy_usage(
                run_process, AGY, cwd=Path(tmp), now=datetime.now(UTC)
            )
        self.assertEqual(snapshot.outcome, "ok", snapshot.detail)
        self.assertTrue(
            AGY_GEMINI_TARGET in snapshot.buckets or AGY_3P_TARGET in snapshot.buckets,
            f"expected at least one known bucket in {snapshot.buckets!r}",
        )


if __name__ == "__main__":
    unittest.main()
