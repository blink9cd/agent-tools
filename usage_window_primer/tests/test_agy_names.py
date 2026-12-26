"""Tests for `agy_names`: naming the third-party quota after the models it covers."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import FIXED_NOW  # noqa: E402 - import follows the sys.path bootstrap above
from _fakes import agy_usage_json  # noqa: E402 - same bootstrap
from agy_names import third_party_name  # noqa: E402 - same bootstrap
from agy_output import parse_agy_usage_json  # noqa: E402 - same bootstrap
from usage_record import LABEL_MAX_CHARS, bounded_label  # noqa: E402 - same bootstrap

# The determinism convention: see test_usage_window_primer.py.
settings.register_profile(
    "deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")

_PREFIX = "Models within this group: "


def _group(description: object, bucket: object = "3p-5h") -> dict[str, object]:
    """One quota group holding *bucket*."""
    return {
        "name": "Claude and GPT models",
        "description": description,
        "buckets": [{"id": bucket}],
    }


class ThirdPartyNameTest(unittest.TestCase):
    """The name is built from the listed models' leading words."""

    def test_names_each_model_family_once_in_order(self) -> None:
        for listed, expected in (
            ("Claude Opus 5.5, Claude Sonnet 5.5", "Antigravity Claude"),
            ("Claude Opus 5.5, GPT-OSS 120B", "Antigravity Claude + GPT"),
            ("GPT-OSS 120B, claude x, Claude y", "Antigravity GPT + claude"),
            (" , --, Claude", "Antigravity Claude"),
        ):
            with self.subTest(listed=listed):
                self.assertEqual(third_party_name([_group(_PREFIX + listed)]), expected)

    def test_either_third_party_bucket_marks_the_group(self) -> None:
        groups: list[object] = [
            "text",
            {"buckets": None},
            {"buckets": ["text", {"id": ["3p-5h"]}]},
            _group(_PREFIX + "Gemini 4", bucket="gemini-5h"),
            _group(_PREFIX + "Claude Opus", bucket="3p-weekly"),
        ]
        self.assertEqual(third_party_name(groups), "Antigravity Claude")

    def test_no_readable_model_list_gives_no_name(self) -> None:
        for description in (None, 7, "", "Claude models", _PREFIX, _PREFIX + "x" * 99):
            with self.subTest(description=description):
                self.assertIsNone(third_party_name([_group(description)]))
        self.assertIsNone(third_party_name([]))

    def test_a_long_list_keeps_the_families_that_fit(self) -> None:
        listed = "Claude, " + "y" * 30 + ", GPT, Mistral, Llama, Qwen"
        self.assertEqual(
            third_party_name([_group(_PREFIX + listed)]),
            "Antigravity Claude + GPT + Mistral",
        )

    def test_the_usage_snapshot_carries_the_name(self) -> None:
        for description, expected in (
            (_PREFIX + "Claude Opus 5.5", "Antigravity Claude"),
            (None, None),
        ):
            with self.subTest(description=description):
                text = agy_usage_json(third_party_description=description)
                snapshot = parse_agy_usage_json(text, "", 0, now=FIXED_NOW)
                self.assertEqual(snapshot.third_party_name, expected)

    @given(st.lists(st.text().map(lambda text: _group(_PREFIX + text)) | st.text()))
    @example([_group(_PREFIX + "\u0661\u200e, \ud800")])
    def test_fuzz_third_party_name(self, groups: list[object]) -> None:
        name = third_party_name(groups)
        if name is not None:
            self.assertTrue(name.startswith("Antigravity "))
            self.assertLessEqual(len(name), LABEL_MAX_CHARS)
            self.assertEqual(bounded_label(name), name)


if __name__ == "__main__":
    unittest.main()
