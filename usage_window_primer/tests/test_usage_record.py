"""Tests for `usage_record`: the stored usage read, and its place in state and config."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import FIXED_NOW, make_config, make_state  # noqa: E402 - import follows the sys.path bootstrap above
from _usage_fakes import (  # noqa: E402 - same bootstrap
    FIVE_HOUR_LIMIT,
    READ_AT,
    SCOPED_LIMIT,
    WEEKLY_LIMIT,
    make_usage,
)
from ping_output import OUTCOME_OK, PingOutcome  # noqa: E402 - same bootstrap
from state_store import (  # noqa: E402 - same bootstrap
    CONFIG_FILENAME,
    EMPTY_TARGET_STATE,
    STATE_FILENAME,
    TARGET_DISPLAY_NAMES,
    StoreError,
    load_config,
    load_state,
    parse_config,
    save_config,
    save_state,
)
from target_names import display_name, display_names  # noqa: E402 - same bootstrap
from usage_record import (  # noqa: E402 - same bootstrap
    LABEL_MAX_CHARS,
    MAX_LIMITS,
    STATUS_FAILED,
    STATUS_SIGNED_OUT,
    bounded_label,
    failed_read,
    parse_usage,
    successful_read,
    usage_payload,
)
from window_rules import apply_outcome  # noqa: E402 - same bootstrap

_USAGE = make_usage(
    FIVE_HOUR_LIMIT, WEEKLY_LIMIT, SCOPED_LIMIT, display_name="Antigravity Claude"
)


class UsageStateTest(unittest.TestCase):
    """The optional ``usage`` object of one target in ``state.json``."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_round_trips_through_the_documented_shape(self) -> None:
        state = make_state(claude=replace(EMPTY_TARGET_STATE, usage=_USAGE))
        save_state(self.state_dir, state)
        raw = json.loads((self.state_dir / STATE_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(raw["format"], 2)
        self.assertIsNone(raw["targets"]["agy_gemini"]["usage"])
        self.assertEqual(
            raw["targets"]["claude"]["usage"],
            {
                "status": "ok",
                "checked_at": "2026-01-01T13:30:00+00:00",
                "read_at": "2026-01-01T13:30:00+00:00",
                "display_name": "Antigravity Claude",
                "limits": [
                    {
                        "kind": "five_hour",
                        "label": "5-hour",
                        "remaining": 0.9,
                        "resets_at": "2026-01-01T17:00:00+00:00",
                    },
                    {
                        "kind": "weekly",
                        "label": "Weekly",
                        "remaining": 0.65,
                        "resets_at": "2026-01-05T20:00:00+00:00",
                    },
                    {
                        "kind": "weekly_scoped",
                        "label": "Weekly Fable",
                        "remaining": 0.8,
                        "resets_at": "2026-01-05T20:00:00+00:00",
                    },
                ],
                "slow_since": None,
                "slow_counted_from": None,
            },
        )
        self.assertEqual(load_state(self.state_dir), state)

    def test_a_state_file_written_before_usage_existed_still_loads(self) -> None:
        save_state(self.state_dir, make_state())
        path = self.state_dir / STATE_FILENAME
        raw = json.loads(path.read_text(encoding="utf-8"))
        for target in raw["targets"].values():
            del target["usage"]
        path.write_text(json.dumps(raw), encoding="utf-8", newline="\n")
        self.assertEqual(load_state(self.state_dir), make_state())

    def test_a_ping_outcome_keeps_the_recorded_usage(self) -> None:
        before = replace(EMPTY_TARGET_STATE, usage=_USAGE)
        after = apply_outcome(before, PingOutcome(OUTCOME_OK, None, ""), FIXED_NOW)
        self.assertEqual(after.usage, _USAGE)

    def test_malformed_usage_is_refused(self) -> None:
        good = usage_payload(_USAGE)
        assert good is not None
        limit = {"kind": "weekly", "label": "Weekly", "remaining": 0.5}
        cases: dict[str, object] = {
            "not an object": [],
            "status not a string": {**good, "status": 5},
            "no status": {**good, "status": None},
            "missing checked_at": {**good, "checked_at": None},
            "bad read_at": {**good, "read_at": "yesterday"},
            "blank name": {**good, "display_name": " "},
            "long name": {**good, "display_name": "x" * (LABEL_MAX_CHARS + 1)},
            "unprintable name": {**good, "display_name": "a\u200eb"},
            "limits not a list": {**good, "limits": {}},
            "too many limits": {**good, "limits": [limit] * (MAX_LIMITS + 1)},
            "limit not an object": {**good, "limits": ["x"]},
            "unknown kind": {**good, "limits": [{**limit, "kind": "daily"}]},
            "no label": {**good, "limits": [{**limit, "label": None}]},
            "no remaining": {**good, "limits": [{**limit, "remaining": None}]},
            "remaining above one": {**good, "limits": [{**limit, "remaining": 1.5}]},
        }
        for label, payload in cases.items():
            with self.subTest(case=label), self.assertRaises(StoreError):
                parse_usage(payload, "state.json")

    def test_a_status_from_a_later_build_reads_as_failed(self) -> None:
        # One unknown word must not cost every target its whole recorded state.
        good = usage_payload(_USAGE)
        assert good is not None
        read = parse_usage({**good, "status": "odd"}, "state.json")
        self.assertEqual(read, replace(_USAGE, status=STATUS_FAILED))

    def test_absent_usage_is_none_both_ways(self) -> None:
        self.assertIsNone(parse_usage(None, "state.json"))
        self.assertIsNone(usage_payload(None))


class UsageReadTest(unittest.TestCase):
    """What one successful or unsuccessful read records."""

    def test_a_successful_read_orders_and_bounds_its_limits(self) -> None:
        limits = (*[SCOPED_LIMIT] * MAX_LIMITS, WEEKLY_LIMIT, FIVE_HOUR_LIMIT)
        read = successful_read(limits, now=FIXED_NOW, display_name=None)
        self.assertEqual(len(read.limits), MAX_LIMITS)
        self.assertEqual(read.limits[:3], (FIVE_HOUR_LIMIT, WEEKLY_LIMIT, SCOPED_LIMIT))
        self.assertEqual((read.status, read.checked_at), ("ok", FIXED_NOW))
        self.assertEqual(read.read_at, FIXED_NOW)

    def test_an_unsuccessful_read_keeps_the_last_good_one(self) -> None:
        for status in (STATUS_FAILED, STATUS_SIGNED_OUT):
            with self.subTest(status=status):
                read = failed_read(_USAGE, status, now=FIXED_NOW)
                self.assertEqual(
                    read, replace(_USAGE, status=status, checked_at=FIXED_NOW)
                )
                self.assertEqual(read.read_at, READ_AT)

    def test_a_first_read_that_fails_has_nothing_to_keep(self) -> None:
        read = failed_read(None, STATUS_FAILED, now=FIXED_NOW)
        self.assertEqual(
            (read.read_at, read.display_name, read.limits), (None, None, ())
        )

    def test_labels_are_printable_and_bounded(self) -> None:
        self.assertEqual(bounded_label("Weekly \x1b[1m\n Fable"), "Weekly [1m Fable")
        self.assertEqual(
            bounded_label("ab " * 40), ("ab " * 40)[:LABEL_MAX_CHARS].strip()
        )
        self.assertEqual(bounded_label("\n\t"), "")


class DisplayNameTest(unittest.TestCase):
    """A target's name: what its last read found, else the built-in one."""

    def test_the_read_name_wins_over_the_built_in_one(self) -> None:
        state = make_state(agy_3p=replace(EMPTY_TARGET_STATE, usage=_USAGE))
        self.assertEqual(
            display_names(state),
            {
                "claude": "Claude",
                "agy_gemini": "Gemini",
                "agy_3p": "Antigravity Claude",
            },
        )

    def test_without_a_read_name_the_built_in_one_stands(self) -> None:
        self.assertEqual(
            TARGET_DISPLAY_NAMES,
            {
                "claude": "Claude",
                "agy_gemini": "Gemini",
                "agy_3p": "Antigravity other models",
            },
        )
        self.assertEqual(display_names(make_state()), TARGET_DISPLAY_NAMES)
        nameless = replace(EMPTY_TARGET_STATE, usage=make_usage())
        self.assertEqual(display_name("agy_3p", nameless), "Antigravity other models")
        self.assertEqual(display_name("odd", EMPTY_TARGET_STATE), "odd")


class ShowUsageConfigTest(unittest.TestCase):
    """``show_usage`` in ``config.json``, independent of ``enabled``."""

    def _payload(self, **claude: object) -> dict[str, object]:
        target = {"binary_path": None, "model": "haiku", "prompt": "Say ok", **claude}
        return {"format": 2, "poll_minutes": 5, "targets": {"claude": target}}

    def test_absent_means_the_same_as_enabled(self) -> None:
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                config = parse_config(self._payload(enabled=enabled))
                self.assertIs(config.targets["claude"].show_usage, enabled)
                self.assertFalse(config.targets["agy_3p"].show_usage)

    def test_a_v1_file_shows_the_claude_usage_it_pings_for(self) -> None:
        payload = {
            "poll_minutes": 5,
            "model": "haiku",
            "prompt": "Say ok",
            "claude_path": "/opt/fake/bin/claude",
        }
        config = parse_config(payload)
        self.assertTrue(config.targets["claude"].show_usage)
        self.assertFalse(config.targets["agy_gemini"].show_usage)

    def test_any_combination_is_kept_and_always_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for enabled, shown in ((True, False), (False, True)):
                with self.subTest(enabled=enabled, shown=shown):
                    config = make_config(
                        enabled=("claude",) if enabled else (),
                        show_usage=("claude",) if shown else (),
                    )
                    save_config(Path(tmp), config)
                    text = (Path(tmp) / CONFIG_FILENAME).read_text(encoding="utf-8")
                    raw = json.loads(text)["targets"]
                    self.assertEqual(
                        [raw[tid]["show_usage"] for tid in ("claude", "agy_3p")],
                        [shown, False],
                    )
                    self.assertEqual(load_config(Path(tmp)), config)

    def test_a_value_that_is_not_a_boolean_is_refused(self) -> None:
        with self.assertRaisesRegex(StoreError, "show_usage"):
            parse_config(self._payload(enabled=True, show_usage="yes"))


if __name__ == "__main__":
    unittest.main()
