"""AGT-P01 tests for ``--mode apply-schedule`` preserving per-target config and state."""

from __future__ import annotations

import plistlib
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
    FIXED_NOW,
    PRIVATE_DIR_MODE,
    install_config,
    make_seams,
    make_state,
)
from _fakes import RunResult  # noqa: E402 - same bootstrap
from cli_modes import infer_agent_enabled  # noqa: E402 - same bootstrap
from launch_agent import ID_COMMAND, LAUNCHCTL, LAUNCHD_LABEL  # noqa: E402 - same bootstrap
from scheduler import InstallRefused  # noqa: E402 - same bootstrap
from state_store import (  # noqa: E402 - same bootstrap
    TargetState,
    load_config,
    load_state,
    save_config,
    save_state,
)
from status_html import STATUS_HTML_FILENAME  # noqa: E402 - same bootstrap
from tick_lock import tick_lock  # noqa: E402 - same bootstrap
from tick_mode import EXIT_SKIPPED  # noqa: E402 - same bootstrap
from usage_window_primer import EXIT_FAILED, EXIT_OK, EXIT_USAGE, main  # noqa: E402 - same bootstrap

_OK: RunResult = (0, "state = running\n", "")
_NOT_FOUND: RunResult = (113, "", "Could not find service")


def _install_launchd() -> dict[tuple[str, str], list[RunResult]]:
    return {
        (ID_COMMAND, "-u"): [(0, "501\n", "")],
        (LAUNCHCTL, "bootout"): [(0, "", "")],
        (LAUNCHCTL, "enable"): [(0, "", "")],
        (LAUNCHCTL, "bootstrap"): [(0, "", "")],
        (LAUNCHCTL, "print"): [_NOT_FOUND, _OK],
    }


class ApplyScheduleTest(unittest.TestCase):
    """AGT-P01: --mode apply-schedule reloads the scheduler without resetting targets."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve()
        self.state_dir = self.home / "state"
        self.plist = self.home / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
        self.claude = self.home / "bin" / "claude"
        self.claude.parent.mkdir()
        self.claude.write_bytes(b"#!/bin/sh\n")
        self.claude.chmod(0o755)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_apply_schedule_preserves_target_config_and_state(self) -> None:
        install_config(
            self.state_dir,
            enabled=("claude",),
            show_usage=("claude",),
            claude_path=str(self.claude),
        )
        base_cfg = load_config(self.state_dir)
        assert base_cfg is not None
        custom_cfg = replace(
            base_cfg,
            poll_minutes=15,
            targets={
                **base_cfg.targets,
                "claude": replace(
                    base_cfg.targets["claude"],
                    model="opus",
                    prompt="Custom ping prompt",
                    weekly_floor=0.25,
                ),
            },
        )
        save_config(self.state_dir, custom_cfg)
        before_cfg = load_config(self.state_dir)
        before_state = make_state(
            claude=TargetState(
                FIXED_NOW + timedelta(hours=2),
                "server",
                FIXED_NOW - timedelta(hours=3),
                FIXED_NOW - timedelta(hours=3),
                "ok",
                0,
                None,
            )
        )
        save_state(self.state_dir, before_state)
        seams, _runner, out, err = make_seams(
            self.home, _install_launchd(), claude=str(self.claude)
        )
        code = main(
            ["--mode", "apply-schedule", "--state-dir", str(self.state_dir)],
            seams=seams,
        )
        self.assertEqual(code, EXIT_OK, err.getvalue())
        self.assertEqual(load_config(self.state_dir), before_cfg)
        self.assertEqual(load_state(self.state_dir), before_state)
        job = plistlib.loads(self.plist.read_bytes())
        self.assertEqual(len(job["StartCalendarInterval"]), 4)
        self.assertIn("Applied schedule", out.getvalue())
        html = (self.state_dir / STATUS_HTML_FILENAME).read_text(encoding="utf-8")
        self.assertNotIn("Primer agent is switched off", html)

    def test_apply_schedule_handles_missing_config_lock_errors_and_unsafe_dir(
        self,
    ) -> None:
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)
        seams, _r, _o, err = make_seams(self.home, {})
        self.assertEqual(
            main(
                ["--mode", "apply-schedule", "--state-dir", str(self.state_dir)],
                seams=seams,
            ),
            EXIT_USAGE,
        )
        self.assertIn("ERROR:", err.getvalue())

        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        with tick_lock(self.state_dir) as free:
            self.assertTrue(free)
            seams_lock, _rl, _ol, _el = make_seams(self.home, {})
            self.assertEqual(
                main(
                    ["--mode", "apply-schedule", "--state-dir", str(self.state_dir)],
                    seams=seams_lock,
                ),
                EXIT_SKIPPED,
            )

        bad_answers = _install_launchd()
        bad_answers[(LAUNCHCTL, "bootstrap")] = [(5, "", "Bootstrap failed: 5")]
        seams_fail, _rf, _of, err_fail = make_seams(self.home, bad_answers)
        self.assertEqual(
            main(
                ["--mode", "apply-schedule", "--state-dir", str(self.state_dir)],
                seams=seams_fail,
            ),
            EXIT_FAILED,
        )
        self.assertIn("ERROR:", err_fail.getvalue())

        seams_refused, _rr, _or, err_refused = make_seams(self.home, {})
        with mock.patch(
            "launch_agent.LaunchdBackend.install",
            side_effect=InstallRefused("launcher broken"),
        ):
            self.assertEqual(
                main(
                    ["--mode", "apply-schedule", "--state-dir", str(self.state_dir)],
                    seams=seams_refused,
                ),
                EXIT_USAGE,
            )
        self.assertIn("launcher broken", err_refused.getvalue())

        seams_unsafe, _ru, _ou, err_unsafe = make_seams(self.home, {})
        with mock.patch(
            "usage_window_primer.state_dir_problem", return_value="unsafe dir"
        ):
            self.assertEqual(
                main(
                    ["--mode", "apply-schedule", "--state-dir", str(self.state_dir)],
                    seams=seams_unsafe,
                ),
                EXIT_USAGE,
            )
        self.assertIn("unsafe dir", err_unsafe.getvalue())

    def test_infer_agent_enabled_handles_unknown_active_and_inactive(self) -> None:
        self.assertIsNone(infer_agent_enabled("unknown (id failed)"))
        self.assertTrue(infer_agent_enabled("loaded"))
        self.assertFalse(infer_agent_enabled("not loaded"))
        self.assertFalse(infer_agent_enabled("registered (Disabled)"))

    def test_tick_does_not_claim_agent_enabled_when_unknown_or_off(self) -> None:
        from tick_runner import TickContext, run_targets_tick

        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        cfg = load_config(self.state_dir)
        assert cfg is not None
        state = make_state()
        for expected in (None, False):
            with self.subTest(agent_enabled=expected):
                ctx = TickContext(
                    state_dir=self.state_dir,
                    now=FIXED_NOW,
                    run=lambda _a, _t, _e, _c: (0, "", ""),
                    environ={},
                    platform="darwin",
                    err=mock.MagicMock(),
                    agent_enabled=expected,
                )
                with mock.patch("tick_runner.write_status_html") as mocked:
                    run_targets_tick(cfg, state, ("claude",), ctx)
                mocked.assert_called_once()
                self.assertIs(mocked.call_args.kwargs["agent_enabled"], expected)

    def test_doctor_scheduler_action_id_splits_missing_from_disabled(self) -> None:
        from doctor import collect_doctor_report
        from state_dir_guard import effective_uid

        class _StubBackend:
            label = "launchd agent"

            def __init__(self, state_text: str) -> None:
                self._state_text = state_text

            def describe_state(self) -> str:
                return self._state_text

        for state_text, expected in (
            ("not installed", "apply_schedule"),
            ("not loaded", "apply_schedule"),
            ("not registered", "apply_schedule"),
            ("missing", "apply_schedule"),
            ("registered (Disabled)", "enable_agent"),
        ):
            with self.subTest(scheduler=state_text):
                report = collect_doctor_report(
                    self.state_dir,
                    _StubBackend(state_text),  # type: ignore[arg-type]
                    platform="darwin",
                    posix=True,
                    euid=effective_uid,
                )
                check = {c.id: c for c in report.checks}["scheduler"]
                self.assertEqual(check.action_id, expected)


if __name__ == "__main__":
    unittest.main()
