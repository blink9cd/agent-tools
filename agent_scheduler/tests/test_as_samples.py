#!/usr/bin/env python3
"""The committed samples match what ``samples/README.md``'s own script produces."""

from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path

from _as_fixtures import SAMPLE_NAME, SAMPLES_DIR

import bounded_run

_TOOL_DIR = SAMPLES_DIR.parent


def _readme_python_script() -> str:
    """Extract the python heredoc inside the first bash block of ``samples/README.md``."""
    text = (SAMPLES_DIR / "README.md").read_text(encoding="utf-8")
    match = re.search(
        r"python - \"\$scratch\" <<'PY'\n(.*?)\nPY", text, flags=re.DOTALL
    )
    if match is None:
        raise AssertionError("samples/README.md is missing its python heredoc")
    return match.group(1)


class SampleTests(unittest.TestCase):
    """Run the README's regeneration script into a temp dir and diff both golden files."""

    def test_readme_script_reproduces_both_golden_files_byte_for_byte(self) -> None:
        script = _readme_python_script()
        with tempfile.TemporaryDirectory() as tmp:
            done = bounded_run.run_bounded(
                [sys.executable, "-c", script, tmp],
                timeout=30.0,
                cwd=_TOOL_DIR,
            )
            self.assertEqual(
                done.returncode,
                0,
                f"README script failed: {done.stderr or done.stdout}",
            )
            xml_out = (
                Path(tmp) / "AppData" / "Local" / "LocalAgents" / f"{SAMPLE_NAME}.xml"
            )
            plist_out = Path(tmp) / "Library" / "LaunchAgents" / f"{SAMPLE_NAME}.plist"
            self.assertEqual(
                xml_out.read_bytes(), (SAMPLES_DIR / f"{SAMPLE_NAME}.xml").read_bytes()
            )
            self.assertEqual(
                plist_out.read_bytes(),
                (SAMPLES_DIR / f"{SAMPLE_NAME}.plist").read_bytes(),
            )


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    unittest.main()
