"""The configs the primer reads and refuses, from the table its menu-bar tray is held to too.

A config only one of them can read is a tray that looks healthy over a primer that sends
nothing. `ConfigCasesTests.swift` in `usage_window_primer_menubar` reads the same
`config_cases.json`, so a case added there is a case for both.
"""

from __future__ import annotations

import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "src"))

from state_store import (  # noqa: E402 - import follows the sys.path bootstrap above
    CONFIG_FILENAME,
    StoreError,
    load_config,
)

_CASES = json.loads((_HERE / "config_cases.json").read_text(encoding="utf-8"))


class ConfigCasesTest(unittest.TestCase):
    """Every case of the table, as a file."""

    def test_each_config_is_read_or_refused_as_the_table_says(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            state_dir = Path(folder)
            for case in _CASES:
                with self.subTest(case=case["name"]):
                    data = (
                        base64.b64decode(case["base64"])
                        if "base64" in case
                        else case["text"].encode("utf-8")
                    )
                    (state_dir / CONFIG_FILENAME).write_bytes(data)
                    try:
                        reads = load_config(state_dir) is not None
                    except StoreError:
                        reads = False
                    self.assertIs(reads, case["reads"])


if __name__ == "__main__":
    unittest.main()
