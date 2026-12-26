"""Tests for `claude_usage`: the free ``claude -p /usage`` read and its parser."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import FAKE_CLAUDE, FIXED_NOW  # noqa: E402 - import follows the sys.path bootstrap above
from _fakes import RunResult, ScriptedRunner  # noqa: E402 - same bootstrap
from _usage_fakes import (  # noqa: E402 - same bootstrap
    SAMPLES,
    SCOPED_LIMIT,
    WEEKLY_LIMIT,
    limit_entry,
    scoped_entry,
    usage_stream,
)
from claude_usage import (  # noqa: E402 - same bootstrap
    CLAUDE_USAGE_TIMEOUT_SECONDS,
    parse_claude_usage,
    read_claude_usage,
)
from ping_runner import DISABLE_CLAUDE_MDS_ENV  # noqa: E402 - same bootstrap
from usage_record import LABEL_MAX_CHARS, UsageLimit  # noqa: E402 - same bootstrap

# The determinism convention: see test_usage_window_primer.py.
settings.register_profile(
    "deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")

_OK_OUTPUT = (SAMPLES / "usage_output_ok.jsonl").read_text(encoding="utf-8")
_SIGNED_OUT_OUTPUT = (SAMPLES / "usage_output_signed_out.jsonl").read_text(
    encoding="utf-8"
)
_JSON_VALUES = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(),
    lambda inner: st.lists(inner) | st.dictionaries(st.text(), inner),
    max_leaves=8,
)
_ENTRIES = st.fixed_dictionaries(
    {
        "kind": st.sampled_from(["weekly_all", "weekly_scoped", "session"])
        | _JSON_VALUES,
        "group": st.sampled_from(["weekly", "five_hour"]) | _JSON_VALUES,
        "percent": st.floats(-10, 200) | _JSON_VALUES,
        "resets_at": st.datetimes(timezones=st.just(UTC)).map(datetime.isoformat)
        | _JSON_VALUES,
        "scope": st.builds(lambda name: {"model": {"display_name": name}}, _JSON_VALUES)
        | _JSON_VALUES,
    }
)


def _parse(limits: object) -> tuple[UsageLimit, ...]:
    """The limits parsed from one read reporting *limits*."""
    return parse_claude_usage(usage_stream(limits), now=FIXED_NOW)


class ParseClaudeUsageTest(unittest.TestCase):
    """The observed ``usage_report`` shape, and everything it must not trust."""

    def test_the_recorded_read_gives_its_weekly_limits(self) -> None:
        self.assertEqual(
            parse_claude_usage(_OK_OUTPUT, now=FIXED_NOW), (WEEKLY_LIMIT, SCOPED_LIMIT)
        )

    def test_the_recorded_signed_out_read_gives_none(self) -> None:
        self.assertEqual(parse_claude_usage(_SIGNED_OUT_OUTPUT, now=FIXED_NOW), ())

    def test_a_five_hour_limit_is_known_by_kind_or_group(self) -> None:
        reset = FIXED_NOW + timedelta(hours=3)
        expected = UsageLimit("five_hour", "5-hour", 0.75, reset)
        for kind, group in (
            ("session", None),
            ("five_hour", "x"),
            ("x", "session"),
            ("x", "five_hour"),
        ):
            with self.subTest(kind=kind, group=group):
                entry = limit_entry(kind, 25, group=group, resets_at=reset.isoformat())
                self.assertEqual(_parse([entry]), (expected,))

    def test_malformed_and_unknown_entries_are_skipped(self) -> None:
        bad: list[object] = [
            "text",
            limit_entry("daily"),
            limit_entry(["weekly_all"], group={"a": 1}),
            limit_entry(percent=None),
            limit_entry(percent=True),
            limit_entry(percent=-1),
            limit_entry(percent=float("nan")),
            limit_entry("weekly_scoped"),
            limit_entry("weekly_scoped", scope={"model": None}),
            scoped_entry(7),
            scoped_entry("\n"),
            limit_entry("session", scope={"model": {"display_name": "Fable"}}),
            # Limits on one surface are not the account's own.
            limit_entry("session", scope={"model": None, "surface": "cowork"}),
            limit_entry(scope={"model": None, "surface": "cowork"}),
        ]
        self.assertEqual(_parse(bad), ())
        self.assertEqual(_parse([*bad, limit_entry()]), (WEEKLY_LIMIT,))

    def test_a_repeated_limit_counts_once(self) -> None:
        entries = [limit_entry(), limit_entry(percent=90), scoped_entry("Fable")]
        self.assertEqual(
            _parse([*entries, scoped_entry("Fable", 70)]), (WEEKLY_LIMIT, SCOPED_LIMIT)
        )

    def test_usage_past_the_limit_leaves_nothing(self) -> None:
        for percent in (100, 104.5, 10**400):
            with self.subTest(percent=percent):
                (limit,) = _parse([limit_entry(percent=percent)])
                self.assertEqual(limit.remaining, 0.0)

    def test_an_unusable_reset_is_dropped_but_not_its_limit(self) -> None:
        for reset in (None, "soon", "2025-12-31T00:00:00+00:00", "9999-12-31T00:00Z"):
            with self.subTest(reset=reset):
                (limit,) = _parse([limit_entry(resets_at=reset)])
                self.assertEqual((limit.remaining, limit.resets_at), (0.65, None))

    def test_a_scoped_name_is_printable_and_bounded(self) -> None:
        (limit,) = _parse([scoped_entry("a\x1bb" + "x" * 100)])
        self.assertTrue(limit.label.startswith("Weekly a bx"))
        self.assertEqual(len(limit.label), LABEL_MAX_CHARS)

    def test_reports_of_another_shape_give_none(self) -> None:
        shapes: tuple[object, ...] = (None, {}, "x")
        for limits in shapes:
            with self.subTest(limits=limits):
                self.assertEqual(_parse(limits), ())
        elsewhere = json.dumps(
            {
                "type": "user",
                "usage_report": {"rate_limits": {"limits": [limit_entry()]}},
            }
        )
        self.assertEqual(parse_claude_usage(elsewhere, now=FIXED_NOW), ())

    @given(st.text() | st.lists(_ENTRIES | _JSON_VALUES).map(usage_stream))
    @example("[" * 100_000)
    def test_fuzz_parse_claude_usage(self, text: str) -> None:
        for limit in parse_claude_usage(text, now=FIXED_NOW):
            self.assertTrue(0.0 <= limit.remaining <= 1.0)
            self.assertTrue(limit.label and limit.label.isprintable())
            self.assertLessEqual(len(limit.label), LABEL_MAX_CHARS)
            if limit.resets_at is not None:
                self.assertGreater(limit.resets_at, FIXED_NOW)


class ReadClaudeUsageTest(unittest.TestCase):
    """One read: its command, and telling signed out from failed."""

    def _read(
        self, usage: RunResult, auth: RunResult | None = None
    ) -> tuple[str, tuple[UsageLimit, ...], ScriptedRunner]:
        answers = {(FAKE_CLAUDE, "/usage"): [usage]}
        if auth is not None:
            answers[(FAKE_CLAUDE, "auth")] = [auth]
        runner = ScriptedRunner(answers)
        with tempfile.TemporaryDirectory() as tmp:
            status, limits = read_claude_usage(
                FAKE_CLAUDE,
                Path(tmp),
                now=FIXED_NOW,
                runner=runner,
                base_env={"PATH": "/usr/bin", "ANTHROPIC_API_KEY": "<placeholder>"},
            )
            self.assertTrue(all(call.cwd == Path(tmp) for call in runner.calls))
        return status, limits, runner

    def test_a_good_read_runs_one_free_command_and_no_probe(self) -> None:
        status, limits, runner = self._read((0, _OK_OUTPUT, ""))
        self.assertEqual((status, limits), ("ok", (WEEKLY_LIMIT, SCOPED_LIMIT)))
        (call,) = runner.calls
        self.assertEqual(
            call.argv,
            [
                FAKE_CLAUDE,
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
            ],
        )
        self.assertEqual(call.timeout, CLAUDE_USAGE_TIMEOUT_SECONDS)
        self.assertEqual(CLAUDE_USAGE_TIMEOUT_SECONDS, 120.0)
        self.assertEqual(call.env, {"PATH": "/usr/bin", DISABLE_CLAUDE_MDS_ENV: "1"})

    def test_no_limits_and_logged_out_is_signed_out(self) -> None:
        status, limits, runner = self._read(
            (0, _SIGNED_OUT_OUTPUT, ""), (1, '{"loggedIn": false}', "")
        )
        self.assertEqual((status, limits), ("signed_out", ()))
        self.assertEqual(runner.commands()[1], [FAKE_CLAUDE, "auth", "status"])

    def test_no_limits_otherwise_is_failed(self) -> None:
        for usage, auth in (
            ((0, _SIGNED_OUT_OUTPUT, ""), (0, '{"loggedIn": true}', "")),
            ((0, _SIGNED_OUT_OUTPUT, ""), (127, "", "no such file")),
            # A failing read is not trusted, whatever it had printed.
            ((1, _OK_OUTPUT, "crashed"), (0, '{"loggedIn": true}', "")),
        ):
            with self.subTest(usage=usage[0], auth=auth[0]):
                status, limits, _runner = self._read(usage, auth)
                self.assertEqual((status, limits), ("failed", ()))


if __name__ == "__main__":
    unittest.main()
