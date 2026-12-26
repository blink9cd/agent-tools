"""Tests for the shipped samples: layout.json, state.json, and config.json."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

import _uwp_fixtures as fx  # noqa: F401 - puts src/ and the shared libraries on sys.path
import uwp_layout

_SAMPLES = Path(__file__).resolve().parents[1] / "samples"
_TARGET_IDS = {"claude", "agy_gemini", "agy_3p"}
_STATE_TARGET_KEYS = {
    "consecutive_failures",
    "failing_since",
    "five_hour_remaining",
    "last_attempt_at",
    "last_outcome",
    "last_ping_at",
    "signed_out_since",
    "slow_counted_from",
    "slow_since",
    "usage",
    "weekly_remaining",
    "weekly_resets_at",
    "window_end_source",
    "window_ends_at",
}
_CONFIG_KEYS = {"format", "poll_minutes", "start", "targets"}
_CONFIG_TARGET_KEYS = {
    "binary_path",
    "enabled",
    "model",
    "prompt",
    "show_usage",
    "weekly_floor",
}
_USAGE_KEYS = {
    "checked_at",
    "display_name",
    "limits",
    "read_at",
    "slow_counted_from",
    "slow_since",
    "status",
}
_LIMIT_KEYS = {"kind", "label", "remaining", "resets_at"}


class SamplesTest(unittest.TestCase):
    """Verify every sample file matches the contract schemas."""

    def test_sample_layout_matches_live_layout(self) -> None:
        live = uwp_layout.load_layout()
        sample = uwp_layout.load_layout(_SAMPLES / "layout.json")
        self.assertEqual(sample, live)

    def test_sample_state_has_expected_keys_and_healthy_values(self) -> None:
        doc = json.loads((_SAMPLES / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(set(doc), {"format", "targets"})
        self.assertEqual(doc["format"], 2)
        self.assertEqual(set(doc["targets"]), _TARGET_IDS)
        for target in doc["targets"].values():
            self.assertEqual(set(target), _STATE_TARGET_KEYS)
        claude = doc["targets"]["claude"]
        self.assertEqual(claude["consecutive_failures"], 0)
        self.assertEqual(claude["last_outcome"], "ok")
        self.assertEqual(claude["window_end_source"], "server")
        gemini = doc["targets"]["agy_gemini"]
        self.assertEqual(gemini["five_hour_remaining"], 0.96)
        self.assertEqual(gemini["weekly_remaining"], 0.88)

    def test_sample_usage_covers_a_good_a_slow_and_a_signed_out_read(self) -> None:
        doc = json.loads((_SAMPLES / "state.json").read_text(encoding="utf-8"))
        usages = {name: target["usage"] for name, target in doc["targets"].items()}
        for usage in usages.values():
            self.assertEqual(set(usage), _USAGE_KEYS)
            for limit in usage["limits"]:
                self.assertEqual(set(limit), _LIMIT_KEYS)
        self.assertEqual(
            {name: usage["status"] for name, usage in usages.items()},
            {"claude": "signed_out", "agy_gemini": "ok", "agy_3p": "timed_out"},
        )

    def test_sample_config_has_expected_keys_and_types(self) -> None:
        doc = json.loads((_SAMPLES / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(set(doc), _CONFIG_KEYS)
        self.assertEqual(doc["format"], 2)
        self.assertIsInstance(doc["poll_minutes"], int)
        self.assertGreater(doc["poll_minutes"], 0)
        self.assertEqual(set(doc["targets"]), _TARGET_IDS)
        for target in doc["targets"].values():
            self.assertEqual(set(target), _CONFIG_TARGET_KEYS)
            self.assertIsInstance(target["enabled"], bool)
            self.assertIsInstance(target["show_usage"], bool)
            self.assertIsInstance(target["model"], str)

    def test_sample_readme_exists_and_mentions_version_mode(self) -> None:
        readme = (_SAMPLES / "README.md").read_text(encoding="utf-8")
        self.assertIn("--mode version", readme)


if __name__ == "__main__":
    unittest.main()
