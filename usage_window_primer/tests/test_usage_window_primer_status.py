"""`--mode status`, the parser, and `main` with its real default seams."""

from __future__ import annotations

import contextlib
import dataclasses
import io
import re
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
    FIXED_NOW,
    install_config,
    make_seams,
    make_state,
)
from _fakes import RunResult  # noqa: E402 - same bootstrap
from launch_agent import ID_COMMAND, LAUNCHCTL, LIVE_TRAY_LAYOUT  # noqa: E402 - same bootstrap
from state_store import TargetState, save_state  # noqa: E402 - same bootstrap
from status_view import format_local  # noqa: E402 - same bootstrap
from window_rules import OUTCOME_WEEKLY_GUARDED  # noqa: E402 - same bootstrap
from usage_window_primer import (  # noqa: E402 - same bootstrap
    EXIT_FAILED,
    EXIT_OK,
    EXIT_USAGE,
    Seams,
    build_parser,
    main,
)

_HOUR = timedelta(hours=1)
_MINUTE = timedelta(minutes=1)
_START = FIXED_NOW - 6 * _HOUR
_ENDS = FIXED_NOW + 3 * _HOUR
_LAST = FIXED_NOW - 2 * _HOUR
_ATTEMPT = FIXED_NOW - 5 * _MINUTE
_SCHEDULER_ROW = "scheduler (launchd agent)"
# A label ends at the first run of two or more spaces; no label or value holds one.
_COLUMN_GAP = re.compile(r" {2,}")


def _answers(
    print_result: RunResult, id_result: RunResult = (0, "501\n", "")
) -> dict[tuple[str, str], list[RunResult]]:
    return {(ID_COMMAND, "-u"): [id_result], (LAUNCHCTL, "print"): [print_result]}


def _parse_sections(text: str) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """Split multi-target status output into (global_rows, per_section_rows)."""
    global_rows: dict[str, str] = {}
    sections: dict[str, dict[str, str]] = {}
    current: dict[str, str] = global_rows
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            current = {}
            sections[line[1:-1]] = current
            continue
        label, value = _COLUMN_GAP.split(line, 1)
        current[label] = value
    return global_rows, sections


class StatusTest(unittest.TestCase):
    """Every recorded fact across targets, and the agent's loaded state."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.state_dir = (self.home / "state").resolve()
        self.state_dir.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _status(
        self, answers: dict[tuple[str, str], list[RunResult]]
    ) -> tuple[int, dict[str, str], dict[str, dict[str, str]], str]:
        seams, _runner, out, err = make_seams(self.home, answers)
        code = main(
            ["--mode", "status", "--state-dir", str(self.state_dir)], seams=seams
        )
        global_rows, sections = _parse_sections(out.getvalue())
        return code, global_rows, sections, err.getvalue()

    def test_status_prints_every_recorded_fact_in_order(self) -> None:
        install_config(self.state_dir, start=_START)
        save_state(
            self.state_dir,
            make_state(
                claude=TargetState(_ENDS, "server", _LAST, _ATTEMPT, "failed", 2, None)
            ),
        )
        code, global_rows, sections, _err = self._status(_answers((0, "", "")))
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(
            list(global_rows.items()),
            [
                ("state dir", str(self.state_dir)),
                ("start", format_local(_START)),
                ("poll interval", "5 min"),
                (_SCHEDULER_ROW, "loaded"),
            ],
        )
        self.assertEqual(
            list(sections["Claude"].items()),
            [
                ("last attempt", f"{format_local(_ATTEMPT)} (failed)"),
                ("last success", format_local(_LAST)),
                ("window ends", f"{format_local(_ENDS)} (server)"),
                ("next ping due", format_local(_ENDS)),
                ("consecutive failures", "2"),
                ("health", "ok"),
            ],
        )
        self.assertEqual(sections["Gemini"], {"status": "disabled"})
        self.assertEqual(sections["Antigravity other models"], {"status": "disabled"})

    def test_status_is_healthy_below_the_failure_threshold(self) -> None:
        install_config(self.state_dir)
        save_state(
            self.state_dir,
            make_state(
                claude=TargetState(_ENDS, "server", _LAST, _ATTEMPT, "failed", 11, None)
            ),
        )
        code, _g, sections, _err = self._status(_answers((0, "", "")))
        self.assertEqual((code, sections["Claude"]["health"]), (EXIT_OK, "ok"))

    def test_status_exits_1_while_an_enabled_target_has_a_failure_streak(self) -> None:
        install_config(self.state_dir)
        save_state(
            self.state_dir,
            make_state(
                claude=TargetState(_ENDS, "server", _LAST, _ATTEMPT, "failed", 12, None)
            ),
        )
        code, _g, sections, _err = self._status(_answers((0, "", "")))
        self.assertEqual(
            (code, sections["Claude"]["health"]),
            (EXIT_FAILED, "failing (12 pings in a row)"),
        )

    def test_status_exits_0_when_only_a_disabled_target_had_prior_failures(
        self,
    ) -> None:
        install_config(self.state_dir, enabled=("claude",))
        save_state(
            self.state_dir,
            make_state(
                agy_gemini=TargetState(None, None, None, _ATTEMPT, "failed", 20, None),
                agy_3p=TargetState(
                    None, None, None, _ATTEMPT, "signed_out", 0, _ATTEMPT
                ),
            ),
        )
        code, _g, sections, _err = self._status(_answers((0, "", "")))
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(sections["Gemini"], {"status": "disabled"})
        self.assertEqual(sections["Antigravity other models"], {"status": "disabled"})

    def test_status_exits_1_when_enabled_agy_target_is_failing(self) -> None:
        install_config(self.state_dir, enabled=("claude", "agy_gemini"))
        save_state(
            self.state_dir,
            make_state(
                agy_gemini=TargetState(None, None, None, _ATTEMPT, "failed", 12, None)
            ),
        )
        code, _g, sections, _err = self._status(_answers((0, "", "")))
        self.assertEqual(code, EXIT_FAILED)
        self.assertEqual(sections["Gemini"]["health"], "failing (12 pings in a row)")

    def test_status_exits_0_when_weekly_guarded_had_prior_failures(self) -> None:
        install_config(self.state_dir, enabled=("agy_gemini",))
        save_state(
            self.state_dir,
            make_state(
                agy_gemini=TargetState(
                    None, None, None, _ATTEMPT, OUTCOME_WEEKLY_GUARDED, 12, None
                )
            ),
        )
        code, _g, sections, _err = self._status(_answers((0, "", "")))
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(sections["Gemini"]["health"], "guarded (weekly floor reached)")

    def test_status_dates_a_failure_by_its_attempt_not_the_last_success(self) -> None:
        install_config(self.state_dir)
        save_state(
            self.state_dir,
            make_state(
                claude=TargetState(
                    _ENDS, "server", _LAST, _ATTEMPT, "failed", 674, None
                )
            ),
        )
        _code, _g, sections, _err = self._status(_answers((0, "", "")))
        claude = sections["Claude"]
        self.assertEqual(
            (claude["last attempt"], claude["last success"]),
            (f"{format_local(_ATTEMPT)} (failed)", format_local(_LAST)),
        )

    def test_status_reads_a_state_written_before_attempts_were_recorded(self) -> None:
        install_config(self.state_dir)
        cases: dict[str | None, str] = {
            "ok": f"{format_local(_LAST)} (ok)",
            "limited": f"{format_local(_LAST)} (limited)",
            "failed": "unknown (failed)",
            None: "never (none)",
        }
        for outcome, expected in cases.items():
            with self.subTest(outcome=outcome):
                source = "server" if outcome is not None else "manual"
                save_state(
                    self.state_dir,
                    make_state(
                        claude=TargetState(_ENDS, source, _LAST, None, outcome, 0, None)
                    ),
                )
                _code, _g, sections, _err = self._status(_answers((0, "", "")))
                claude = sections["Claude"]
                self.assertEqual(
                    (claude["last attempt"], claude["last success"]),
                    (expected, format_local(_LAST)),
                )

    def test_status_shows_the_next_tick_when_the_ping_is_already_due(self) -> None:
        install_config(self.state_dir)
        _code, global_rows, sections, _err = self._status(_answers((0, "", "")))
        claude = sections["Claude"]
        self.assertEqual(claude["next ping due"], "at the next tick")
        self.assertEqual(global_rows["start"], "not set")
        self.assertEqual(claude["last attempt"], "never (none)")
        self.assertEqual(claude["last success"], "never")
        self.assertEqual(claude["window ends"], "unknown (none)")

    def test_status_reports_an_agent_that_is_not_loaded(self) -> None:
        install_config(self.state_dir)
        _code, global_rows, _s, _err = self._status(
            _answers((113, "", "Could not find service"))
        )
        self.assertEqual(global_rows[_SCHEDULER_ROW], "not loaded")

    def test_status_reports_an_unknown_agent_when_id_fails(self) -> None:
        install_config(self.state_dir)
        _code, global_rows, _s, _err = self._status(
            _answers((0, "", ""), id_result=(1, "", "id: failed"))
        )
        self.assertTrue(global_rows[_SCHEDULER_ROW].startswith("unknown ("))

    def test_status_reports_an_unknown_agent_when_print_is_unreadable(self) -> None:
        install_config(self.state_dir)
        _code, global_rows, _s, _err = self._status(_answers((124, "", "timed out")))
        self.assertTrue(global_rows[_SCHEDULER_ROW].startswith("unknown ("))

    def test_status_without_an_install_exits_2(self) -> None:
        code, global_rows, sections, err = self._status({})
        self.assertEqual((code, global_rows, sections), (EXIT_USAGE, {}, {}))
        self.assertIn("Reset Settings or Install", err)


class ParserAndMainTest(unittest.TestCase):
    """The parser's contract and the real default seams."""

    def test_main_builds_real_seams_when_none_are_given(self) -> None:
        with (
            tempfile.TemporaryDirectory() as tmp,
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            code = main(["--mode", "status", "--state-dir", tmp])
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("Reset Settings or Install", err.getvalue())

    def test_default_seams_read_the_real_clock_and_path(self) -> None:
        seams = Seams()
        self.assertLess(abs(seams.now() - datetime.now(UTC)), timedelta(seconds=5))
        self.assertIsNone(seams.which("usage_window_primer-no-such-command"))

    def test_default_seams_name_the_live_tray_layout(self) -> None:
        # Only the production seams read the tray's real layout.json.
        self.assertEqual(Seams().tray_layout(), LIVE_TRAY_LAYOUT)

    def test_backend_skips_install_seams_when_not_installing_posix(self) -> None:
        from usage_window_primer import _backend

        def forbid() -> object:
            raise AssertionError("install-only seam must not be evaluated")

        seams = dataclasses.replace(
            Seams(home=Path("/opt/fake/home"), platform="darwin"),
            tray_layout=forbid,  # type: ignore[arg-type]
            launcher=forbid,  # type: ignore[arg-type]
        )
        _backend(seams)
        win_seams = dataclasses.replace(seams, platform="win32")
        _backend(win_seams, for_install=True)

    def test_help_shows_defaults_and_prerequisites(self) -> None:
        default_dir = Path("/opt/fake/state")
        text = build_parser(default_dir).format_help()
        for fragment in (
            "(default: 5)",
            f"(default: {default_dir})",
            "Prerequisites: macOS (a launchd user agent) or Windows (a Task Scheduler "
            "task)",
            "--mode apply-schedule to change schedule settings",
            "Exit codes:",
            "the scheduler did not confirm the job",
            "--mode status found a failure streak",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, " ".join(text.split()))
        self.assertNotIn(
            "and again to change schedule settings", " ".join(text.split())
        )

    def test_mode_is_required(self) -> None:
        with (
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as caught,
        ):
            build_parser(Path("/opt/fake/state")).parse_args([])
        self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
